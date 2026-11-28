import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).parent))
import server


class FakeClock:
    now = 100.0

    @classmethod
    def monotonic(cls):
        return cls.now


class ViewerCacheTests(unittest.TestCase):
    def setUp(self):
        self.cache_lock = server._viewer_cache_lock
        self.cache_lock.acquire()
        server._viewer_cache.clear()
        self.cache_lock.release()
        FakeClock.now = 100.0

    def test_cache_is_case_insensitive_and_expires_after_ttl(self):
        with patch.object(server, "time", SimpleNamespace(monotonic=FakeClock.monotonic)):
            server.cache_viewer_count("SealHud", 42)
            self.assertEqual(server.get_cached_viewer_count("sealhud"), 42)

            FakeClock.now += server.VIEWER_CACHE_TTL
            self.assertIsNone(server.get_cached_viewer_count("SEALHUD"))

    def test_zero_viewers_is_cached_value(self):
        with patch.object(server, "time", SimpleNamespace(monotonic=FakeClock.monotonic)):
            server.cache_viewer_count("offlinechannel", 0)
            self.assertEqual(server.get_cached_viewer_count("offlinechannel"), 0)


class RequestLimiterTests(unittest.TestCase):
    def test_per_ip_burst_limit_refills(self):
        FakeClock.now = 200.0
        with patch.object(server, "time", SimpleNamespace(monotonic=FakeClock.monotonic)):
            limiter = server.RequestLimiter()
            for _ in range(server.CLIENT_BURST):
                self.assertEqual(limiter.allow("127.0.0.1"), (True, 0))

            allowed, retry_after = limiter.allow("127.0.0.1")
            self.assertFalse(allowed)
            self.assertGreaterEqual(retry_after, 1)
            FakeClock.now += 1 / server.CLIENT_RATE
            self.assertEqual(limiter.allow("127.0.0.1"), (True, 0))

    def test_global_limit_applies_across_clients(self):
        FakeClock.now = 300.0
        with patch.object(server, "time", SimpleNamespace(monotonic=FakeClock.monotonic)):
            limiter = server.RequestLimiter()
            for index in range(server.GLOBAL_BURST):
                self.assertEqual(limiter.allow(f"192.0.2.{index}"), (True, 0))

            allowed, retry_after = limiter.allow("192.0.2.200")
            self.assertFalse(allowed)
            self.assertGreaterEqual(retry_after, 1)


class YouTubeLookupTests(unittest.TestCase):
    def setUp(self):
        with server._youtube_cache_lock:
            server._youtube_channel_cache.clear()
            server._youtube_live_cache.clear()

    def test_handle_uses_handle_lookup_and_caches_live_search(self):
        responses = [
            {"items": [{"id": "UC123"}]},
            {"items": [{"id": {"videoId": "video123"}}]},
            {"items": [{"id": "video123", "liveStreamingDetails": {"activeLiveChatId": "chat123"}}]},
            {"items": [{"id": "video123", "liveStreamingDetails": {"activeLiveChatId": "chat123", "concurrentViewers": "27"}}]},
        ]
        calls = []

        def fake_get(resource, params):
            calls.append((resource, params))
            return responses.pop(0)

        with patch.object(server, "youtube_get", side_effect=fake_get), patch.object(server.time, "monotonic", return_value=100):
            first = server.youtube_live_video("@streamer")
            second = server.youtube_live_video("@streamer")

        self.assertEqual(first["liveStreamingDetails"]["activeLiveChatId"], "chat123")
        self.assertEqual(second["liveStreamingDetails"]["concurrentViewers"], "27")
        self.assertEqual([call[0] for call in calls], ["channels", "search", "videos", "videos"])
        self.assertEqual(calls[0][1]["forHandle"], "streamer")

    def test_display_name_lookup_requires_exact_title(self):
        with patch.object(server, "youtube_get", return_value={"items": [
            {"id": {"channelId": "wrong"}, "snippet": {"title": "Streamer Clips"}},
            {"id": {"channelId": "right"}, "snippet": {"title": "Streamer"}},
        ]}) as api:
            with patch.object(server.time, "monotonic", return_value=200):
                self.assertIsNone(server.youtube_live_video("Streamer"))

        self.assertEqual(api.call_args_list[0].args[0], "search")
        self.assertEqual(server._youtube_channel_cache["streamer"], "right")

    def test_youtube_chat_poll_interval_respects_daily_quota_floor(self):
        self.assertEqual(server.YOUTUBE_CHAT_MIN_POLL_MS, 120000)
        self.assertTrue(server.valid_youtube_channel("Café racers"))
        self.assertFalse(server.valid_youtube_channel("bad\nchannel"))

    def test_chat_endpoint_returns_platform_neutral_text_messages(self):
        chat = {
            "items": [{
                "id": "message-id",
                "snippet": {"type": "textMessageEvent", "textMessageDetails": {"messageText": "hello"}, "publishedAt": "2026-11-28T12:00:00Z"},
                "authorDetails": {"channelId": "UC123", "displayName": "Viewer", "isChatModerator": True},
            }],
        }
        messages = server.parse_youtube_chat(chat)
        self.assertEqual(messages[0]["text"], "hello")
        self.assertEqual(messages[0]["badges"], ["moderator"])
        self.assertEqual(messages[0]["login"], "UC123")

if __name__ == "__main__":
    unittest.main()
