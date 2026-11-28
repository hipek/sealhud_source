"""Small read-only Twitch Helix viewer-count proxy."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections import OrderedDict
import json
import os
from pathlib import Path
import re
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen


def load_dotenv(path=Path(__file__).resolve().parents[2] / ".env"):
    """Load simple KEY=VALUE entries without overriding process environment."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if value[:1] in ("'", '"') and value[-1:] == value[:1]:
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


load_dotenv()
CLIENT_ID = os.environ.get("TWITCH_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("TWITCH_CLIENT_SECRET", "")
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "")
PORT = int(os.environ.get("PORT", "8000"))
TOKEN_URL = "https://id.twitch.tv/oauth2/token"
STREAMS_URL = "https://api.twitch.tv/helix/streams"
CHANNEL_RE = re.compile(r"^[A-Za-z0-9_]{1,25}$")
VIEWER_CACHE_TTL = 30
CLIENT_RATE = 30 / 60  # sustained requests per second per IP
CLIENT_BURST = 10
GLOBAL_RATE = 120 / 60  # protects Twitch quota across all clients
GLOBAL_BURST = 30
MAX_TRACKED_CLIENTS = 4096
_token_lock = threading.Lock()
_access_token = None
_token_expires_at = 0.0
_viewer_cache_lock = threading.Lock()
_viewer_cache = {}
_youtube_cache_lock = threading.Lock()
_youtube_channel_cache = {}
_youtube_live_cache = {}
YOUTUBE_API = "https://www.googleapis.com/youtube/v3"
YOUTUBE_LIVE_CACHE_TTL = 30 * 60
YOUTUBE_CHAT_MIN_POLL_MS = 120000


def valid_youtube_channel(value):
    return bool(value) and len(value) <= 100 and not any(ord(char) < 32 or ord(char) == 127 for char in value)


def youtube_get(resource, params):
    params = dict(params)
    params["key"] = YOUTUBE_API_KEY
    request = Request(f"{YOUTUBE_API}/{resource}?{urlencode(params)}")
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def youtube_live_video(channel):
    key = channel.lower()
    now = time.monotonic()
    with _youtube_cache_lock:
        channel_id = _youtube_channel_cache.get(key)
        live_cached = _youtube_live_cache.get(key)
        if live_cached and now < live_cached[0]:
            video_id = live_cached[1]
        else:
            video_id = None
    if channel_id is None:
        # Handles resolve cheaply; display names use one cached channel search.
        if channel.startswith("@"):
            channels = youtube_get("channels", {"part": "snippet", "forHandle": channel[1:]})
        else:
            channels = youtube_get("search", {"part": "snippet", "type": "channel", "q": channel, "maxResults": 5})
        items = channels.get("items", [])
        if channel.startswith("@"):
            channel_id = items[0].get("id") if items else ""
        else:
            normalized = " ".join(channel.casefold().split())
            match = next((item for item in items if " ".join(item.get("snippet", {}).get("title", "").casefold().split()) == normalized), None)
            channel_id = match.get("id", {}).get("channelId") if match else ""
        with _youtube_cache_lock:
            _youtube_channel_cache[key] = channel_id
    if not channel_id:
        with _youtube_cache_lock:
            _youtube_live_cache[key] = (now + YOUTUBE_LIVE_CACHE_TTL, None)
        return None
    if not live_cached or now >= live_cached[0]:
        videos = youtube_get("search", {"part": "snippet", "type": "video", "eventType": "live", "channelId": channel_id, "maxResults": 1})
        video_items = videos.get("items", [])
        video_id = video_items[0].get("id", {}).get("videoId") if video_items else None
        with _youtube_cache_lock:
            _youtube_live_cache[key] = (now + YOUTUBE_LIVE_CACHE_TTL, video_id)
    if not video_id:
        return None
    details = youtube_get("videos", {"part": "snippet,liveStreamingDetails", "id": video_id})
    video_items = details.get("items", [])
    if not video_items:
        with _youtube_cache_lock:
            _youtube_live_cache[key] = (now + YOUTUBE_LIVE_CACHE_TTL, None)
        return None
    video = video_items[0]
    if video.get("liveStreamingDetails", {}).get("actualEndTime"):
        with _youtube_cache_lock:
            _youtube_live_cache[key] = (now + YOUTUBE_LIVE_CACHE_TTL, None)
        return None
    return video


def parse_youtube_chat(chat):
    messages = []
    for item in chat.get("items", []):
        snippet = item.get("snippet", {})
        author = item.get("authorDetails", {})
        text = snippet.get("textMessageDetails", {}).get("messageText")
        if not text and snippet.get("hasDisplayContent"):
            text = snippet.get("displayMessage")
        if not isinstance(text, str):
            continue
        messages.append({
            "id": item.get("id", ""),
            "login": author.get("channelId", "youtube"),
            "display_name": author.get("displayName", "YouTube viewer"),
            "color": "",
            "badges": [badge for active, badge in (
                (author.get("isChatOwner"), "broadcaster"),
                (author.get("isChatModerator"), "moderator"),
                (author.get("isChatSponsor"), "subscriber"),
            ) if active],
            "text": text,
            "time": snippet.get("publishedAt", ""),
        })
    return messages


class RequestLimiter:
    """Token-bucket limits per-client traffic and total upstream load."""

    def __init__(self):
        self._lock = threading.Lock()
        self._clients = OrderedDict()
        self._global_tokens = GLOBAL_BURST
        self._global_updated = time.monotonic()

    @staticmethod
    def _refill(tokens, updated, now, rate, capacity):
        return min(capacity, tokens + max(0.0, now - updated) * rate)

    def allow(self, client_ip):
        now = time.monotonic()
        with self._lock:
            self._global_tokens = self._refill(
                self._global_tokens, self._global_updated, now,
                GLOBAL_RATE, GLOBAL_BURST
            )
            self._global_updated = now

            client = self._clients.get(client_ip)
            if client is None:
                client = [CLIENT_BURST, now, now]
            tokens = self._refill(client[0], client[1], now, CLIENT_RATE, CLIENT_BURST)
            client[0], client[1], client[2] = tokens, now, now
            self._clients[client_ip] = client
            self._clients.move_to_end(client_ip)
            while self._clients and now - next(iter(self._clients.values()))[2] > 120:
                self._clients.popitem(last=False)
            while len(self._clients) > MAX_TRACKED_CLIENTS:
                self._clients.popitem(last=False)

            waits = []
            if tokens < 1:
                waits.append((1 - tokens) / CLIENT_RATE)
            if self._global_tokens < 1:
                waits.append((1 - self._global_tokens) / GLOBAL_RATE)
            if waits:
                return False, max(1, int(max(waits) + 0.999))

            client[0] -= 1
            self._global_tokens -= 1
            return True, 0


_request_limiter = RequestLimiter()


def get_cached_viewer_count(channel):
    now = time.monotonic()
    with _viewer_cache_lock:
        for key, (_, expires_at) in list(_viewer_cache.items()):
            if expires_at <= now:
                del _viewer_cache[key]
        cached = _viewer_cache.get(channel.lower())
        return cached[0] if cached else None


def cache_viewer_count(channel, count):
    with _viewer_cache_lock:
        _viewer_cache[channel.lower()] = (count, time.monotonic() + VIEWER_CACHE_TTL)


def get_app_token():
    """Return cached app token; fetch a replacement before it expires."""
    global _access_token, _token_expires_at
    with _token_lock:
        if _access_token and time.monotonic() < _token_expires_at - 60:
            return _access_token
        body = urlencode({
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "grant_type": "client_credentials",
        }).encode()
        request = Request(TOKEN_URL, data=body, method="POST")
        with urlopen(request, timeout=10) as response:
            data = json.load(response)
        _access_token = data["access_token"]
        _token_expires_at = time.monotonic() + int(data["expires_in"])
        return _access_token


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            return self.respond(200, {"status": "ok"})
        if parsed.path in ("/api/youtube/viewers", "/api/youtube/chat"):
            channel = parse_qs(parsed.query).get("channel", [""])[0].strip()
            if not valid_youtube_channel(channel):
                return self.respond(400, {"error": "invalid_channel"})
            if not YOUTUBE_API_KEY:
                return self.respond(503, {"error": "proxy_not_configured"})
            allowed, retry_after = _request_limiter.allow(self.client_address[0])
            if not allowed:
                self.send_response(429)
                self.send_header("Retry-After", str(retry_after))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            try:
                video = youtube_live_video(channel)
                if not video:
                    return self.respond(200, {"channel": channel, "live": False, "viewer_count": 0, "messages": [], "polling_interval_ms": 30000})
                details = video.get("liveStreamingDetails", {})
                if parsed.path == "/api/youtube/viewers":
                    count = details.get("concurrentViewers")
                    # YouTube omits this field when count is hidden or unavailable.
                    return self.respond(200, {"channel": channel, "live": True, "viewer_count": int(count) if count is not None else None})

                chat_id = details.get("activeLiveChatId")
                viewer_count = details.get("concurrentViewers")
                if not chat_id:
                    return self.respond(200, {"channel": channel, "live": True, "viewer_count": int(viewer_count) if viewer_count is not None else None, "chat_available": False, "messages": [], "polling_interval_ms": 30000})
                query = {"part": "snippet,authorDetails", "liveChatId": chat_id, "maxResults": 200}
                page_token = parse_qs(parsed.query).get("pageToken", [""])[0]
                if page_token:
                    query["pageToken"] = page_token
                chat = youtube_get("liveChat/messages", query)
                messages = parse_youtube_chat(chat)
                return self.respond(200, {
                    "channel": channel,
                    "live": True,
                    "viewer_count": int(viewer_count) if viewer_count is not None else None,
                    "chat_available": True,
                    "messages": messages,
                    "next_page_token": chat.get("nextPageToken", ""),
                    "polling_interval_ms": max(YOUTUBE_CHAT_MIN_POLL_MS, int(chat.get("pollingIntervalMillis", 5000))),
                })
            except HTTPError as error:
                if parsed.path == "/api/youtube/chat" and error.code == 403:
                    try:
                        reason = json.loads(error.read()).get("error", {}).get("errors", [{}])[0].get("reason", "")
                    except (ValueError, IndexError, AttributeError):
                        reason = ""
                    if reason == "liveChatDisabled":
                        count = video.get("liveStreamingDetails", {}).get("concurrentViewers")
                        return self.respond(200, {"channel": channel, "live": True, "viewer_count": int(count) if count is not None else None, "chat_available": False, "messages": [], "polling_interval_ms": YOUTUBE_CHAT_MIN_POLL_MS})
                    if reason == "liveChatEnded":
                        with _youtube_cache_lock:
                            _youtube_live_cache[channel.lower()] = (time.monotonic(), None)
                self.log_error("YouTube API returned HTTP %s", error.code)
                return self.respond(502, {"error": "youtube_api_error"})
            except (URLError, TimeoutError, ValueError, KeyError, TypeError) as error:
                self.log_error("YouTube request failed: %s", error)
                return self.respond(502, {"error": "youtube_request_failed"})
        if parsed.path != "/api/twitch/viewers":
            return self.respond(404, {"error": "not_found"})
        channel = parse_qs(parsed.query).get("channel", [""])[0]
        if not CHANNEL_RE.fullmatch(channel):
            return self.respond(400, {"error": "invalid_channel"})
        allowed, retry_after = _request_limiter.allow(self.client_address[0])
        if not allowed:
            self.send_response(429)
            self.send_header("Retry-After", str(retry_after))
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-store")
            body = json.dumps({"error": "rate_limited"}).encode()
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if not CLIENT_ID or not CLIENT_SECRET:
            return self.respond(503, {"error": "proxy_not_configured"})

        cached_count = get_cached_viewer_count(channel)
        if cached_count is not None:
            return self.respond(200, {"channel": channel, "viewer_count": cached_count})

        try:
            token = get_app_token()
            query = urlencode({"user_login": channel})
            request = Request(f"{STREAMS_URL}?{query}", headers={
                "Client-Id": CLIENT_ID,
                "Authorization": f"Bearer {token}",
            })
            with urlopen(request, timeout=10) as response:
                streams = json.load(response).get("data", [])
            count = streams[0]["viewer_count"] if streams else 0
            cache_viewer_count(channel, count)
            return self.respond(200, {"channel": channel, "viewer_count": count})
        except HTTPError as error:
            # One refresh/retry handles tokens revoked before advertised expiry.
            if error.code == 401:
                global _token_expires_at
                with _token_lock:
                    _token_expires_at = 0
                try:
                    token = get_app_token()
                    request = Request(f"{STREAMS_URL}?{urlencode({'user_login': channel})}", headers={
                        "Client-Id": CLIENT_ID,
                        "Authorization": f"Bearer {token}",
                    })
                    with urlopen(request, timeout=10) as response:
                        streams = json.load(response).get("data", [])
                    count = streams[0]["viewer_count"] if streams else 0
                    cache_viewer_count(channel, count)
                    return self.respond(200, {"channel": channel, "viewer_count": count})
                except Exception:
                    pass
            self.log_error("Twitch API returned HTTP %s", error.code)
            return self.respond(502, {"error": "twitch_api_error"})
        except (URLError, TimeoutError, ValueError, KeyError) as error:
            self.log_error("Twitch request failed: %s", error)
            return self.respond(502, {"error": "twitch_request_failed"})

    def log_message(self, format, *args):
        # Avoid access logs echoing untrusted request strings.
        super().log_message(format, *args)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
