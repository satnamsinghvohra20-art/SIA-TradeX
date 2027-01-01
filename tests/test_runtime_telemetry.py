"""Offline tests for operational instrumentation and best-effort notifications."""
import logging
from threading import Event
import unittest

from core.cache import TTLCache
from core.notifications import NotificationDispatcher
from core.telemetry import ResearchTelemetry


class RuntimeTests(unittest.TestCase):
    def test_cache_counters_and_expiry(self):
        now = [0.0]
        cache = TTLCache(capacity=1, clock=lambda: now[0])
        self.assertEqual(cache.get("x", 1, lambda: 4), 4)
        self.assertEqual(cache.get("x", 1, lambda: 9), 4)
        now[0] = 2
        self.assertIsNone(cache.get("x", 1, lambda: None))
        cache.get("y", 1, lambda: 6)
        s = cache.stats()
        self.assertEqual((s["requests"], s["hits"], s["misses"]), (4, 1, 3))
        self.assertEqual((s["refreshes"], s["empty_refreshes"], s["evictions"]), (3, 1, 1))

    def test_failed_loader_counted_not_cached(self):
        cache = TTLCache()
        def fail():
            raise RuntimeError("loader failed")
        with self.assertRaises(RuntimeError):
            cache.get("x", 2, fail)
        self.assertEqual(cache.stats()["loader_errors"], 1)
        self.assertEqual(cache.get("x", 2, lambda: 42), 42)
        self.assertEqual(cache.stats()["refreshes"], 2)

    def test_telemetry_bounded_samples_percentiles(self):
        t = ResearchTelemetry(capacity=3)
        for millis in (1, 2, 3, 4):
            t.duration("position_monitor", millis / 1000)
        t.record_error("position_monitor")
        metrics = t.snapshot()["timing"]["position_monitor"]
        self.assertEqual(metrics, {"observations": 4, "samples": 3, "p50_ms": 3.0,
                                   "p95_ms": 4.0, "max_ms": 4.0, "errors": 1})
        self.assertIsNone(t.snapshot()["timing"]["entry_path"]["p95_ms"])

    def test_telemetry_admission_counts_bounded(self):
        t = ResearchTelemetry()
        t.record_admission(True)
        for i in range(100):
            t.record_admission(False, f"Reason {i}")
        s = t.snapshot()
        self.assertEqual(s["accepted_entries"], 1)
        self.assertEqual(s["rejected_entries"], 100)
        self.assertEqual(sum(s["rejection_reasons"].values()), 100)
        self.assertLessEqual(len(s["rejection_reasons"]), 32)

    def test_notification_queue_does_not_wait_for_blocked_callback(self):
        d = NotificationDispatcher(capacity=1)
        started, release, second_finished = Event(), Event(), Event()
        def slow():
            started.set()
            release.wait(2)
        try:
            self.assertTrue(d.submit(slow))
            self.assertTrue(started.wait(1))
            self.assertTrue(d.submit(second_finished.set))
            with self.assertLogs("core.notifications", logging.WARNING):
                self.assertFalse(d.submit(lambda: None))
            self.assertEqual(d.snapshot()["dropped"], 1)
            self.assertFalse(second_finished.is_set())
        finally:
            release.set()
            d.close(2)
        self.assertTrue(second_finished.is_set())
        self.assertEqual(d.snapshot()["completed_callbacks"], 2)

    def test_callback_failure_does_not_stop_dispatcher(self):
        d = NotificationDispatcher()
        completed = Event()
        def fail():
            raise RuntimeError("sensitive sample")
        with self.assertLogs("core.notifications", logging.WARNING) as logs:
            self.assertTrue(d.submit(fail))
            self.assertTrue(d.submit(completed.set))
            self.assertTrue(completed.wait(1))
            d.close(2)
        self.assertEqual(d.snapshot()["callback_errors"], 1)
        self.assertEqual(d.snapshot()["completed_callbacks"], 1)
        self.assertNotIn("sensitive sample", str(logs.output))
        self.assertFalse(d.submit(lambda: None))


if __name__ == "__main__":
    unittest.main()
