"""Small read-only Twitch Helix viewer-count proxy."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections import OrderedDict
import json
import os
import re
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen


CLIENT_ID = os.environ.get("TWITCH_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("TWITCH_CLIENT_SECRET", "")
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
