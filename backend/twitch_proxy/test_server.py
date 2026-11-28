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


if __name__ == "__main__":
    unittest.main()
