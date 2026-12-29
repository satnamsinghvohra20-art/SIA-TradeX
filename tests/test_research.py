"""Offline tests (no exchange, news, AI, or network credentials)."""
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Lock, Barrier
from types import SimpleNamespace

from core.cache import TTLCache
from core.models import Signal
from core.queue import SignalQueue
from core.paper_research import admission_reason, fresh_quote, net_closed_pnl
from core.research_metrics import summarize


class ResearchTests(unittest.TestCase):
    def test_duplicate_source_not_counted_twice(self):
        q = SignalQueue()
        for _ in range(100):
            q.add(Signal(symbol="BTCUSDT", direction="LONG", source="same", reason="repeat", score=3))
        q.add(Signal(symbol="BTCUSDT", direction="LONG", source="other", reason="independent", score=2))
        self.assertEqual(q.pending_count(), 2)
        self.assertEqual(q.flush_merged()[0]["score"], 5)
        self.assertEqual(q.pending_count(), 0)

    def test_score_cap_and_priority(self):
        q = SignalQueue()
        for i in range(10):
            q.add(Signal(symbol="BTCUSDT", direction="LONG", source=str(i), reason="test", score=5))
        q.add(Signal(symbol="ETHUSDT", direction="LONG", source="other", reason="test", score=2))
        self.assertEqual([r["score"] for r in q.flush_merged()], [8, 2])

    def test_stale_and_future_signals(self):
        q = SignalQueue()
        for ts in (time.time() - 50, time.time() + 50):
            q.add(Signal(symbol="BTCUSDT", direction="LONG", source="manual", reason="test", manual=True, ts=ts))
            q.add(Signal(symbol="BTCUSDT", direction="LONG", source="quant_scalper", reason="test", ts=ts))
        self.assertEqual(q.pending_count(), 0)

    def test_queue_is_bounded(self):
        q = SignalQueue()
        q.MAX_PENDING = 3
        for i in range(8):
            q.add(Signal(symbol=str(i), direction="LONG", source="test", reason="test"))
        self.assertEqual(q.pending_count(), 3)

    def test_cache_expiry_drops_old_value(self):
        now = [0.0]
        cache = TTLCache(clock=lambda: now[0])
        self.assertEqual(cache.get("a", 2, lambda: 10), 10)
        now[0] = 1
        self.assertEqual(cache.get("a", 2, lambda: 20), 10)
        now[0] = 3
        self.assertIsNone(cache.get("a", 2, lambda: None))
        self.assertIsNone(cache.peek("a", 2))

    def test_cache_single_flight(self):
        calls = []
        cache = TTLCache()
        lock = Lock()
        barrier = Barrier(16)
        def loader():
            with lock:
                calls.append(1)
            time.sleep(0.01)
            return 42
        def get(_):
            barrier.wait()
            return cache.get("symbol", 2, loader)
        with ThreadPoolExecutor(max_workers=16) as pool:
            values = list(pool.map(get, range(16)))
        self.assertEqual(values, [42] * 16)
        self.assertEqual(len(calls), 1)

    def test_cache_capacity(self):
        cache = TTLCache(capacity=2)
        for k in "abc":
            cache.get(k, 10, lambda: k)
        self.assertIsNone(cache.peek("a", 10))
        self.assertEqual(cache.peek("c", 10), "c")

    def test_quote_freshness_and_geometry(self):
        self.assertTrue(fresh_quote(99, 101, 1, 2))
        self.assertFalse(fresh_quote(101, 99, 1, 2))
        self.assertFalse(fresh_quote(99, 101, 1, 7))
        self.assertFalse(fresh_quote(float("nan"), 101, 1, 2))
        self.assertFalse(fresh_quote(99, 101, 3, 2))

    def gate(self, **overrides):
        kw = dict(symbol="BTCUSDT", direction="LONG", size=20, equity=1000,
                  price=100, atr=2, stop=98, target=105, leverage=3,
                  fee_rate=0.0005, risk_pct=1.5, min_size=10, max_size=65,
                  positions=[], max_positions=2, max_per_symbol=1, max_heat=.50,
                  correlation_groups={"cluster": {"BTCUSDT", "ETHUSDT"}},
                  correlation_limit=.15)
        kw.update(overrides)
        return admission_reason(**kw)

    def test_gate_accepts_only_valid_inputs(self):
        self.assertEqual(self.gate(), "")
        self.assertIn("Invalid", self.gate(size=float("nan")))
        self.assertIn("bounds", self.gate(size=70))
        self.assertIn("geometry", self.gate(stop=102))
        self.assertIn("risk budget", self.gate(stop=10))
        self.assertIn("fees", self.gate(target=100.01))

    def test_gate_checks_full_candidate_exposure(self):
        position = SimpleNamespace(symbol="ETHUSDT", direction="LONG", usdt_size=140)
        self.assertIn("Correlation", self.gate(positions=[position]))
        position.symbol = "BTCUSDT"
        self.assertIn("Per-symbol", self.gate(positions=[position]))
        self.assertIn("Conflicting", self.gate(positions=[position], direction="SHORT",
            stop=102, target=95, max_per_symbol=2))

    def test_gate_blocks_total_heat(self):
        position = SimpleNamespace(symbol="OTHER", direction="LONG", usdt_size=490)
        self.assertIn("heat", self.gate(positions=[position]))

    def test_closed_costs_and_partial_fee_allocation(self):
        self.assertAlmostEqual(net_closed_pnl(0, 100, 100, .0005), -.1)
        self.assertAlmostEqual(net_closed_pnl(5, 100, 105, .0005),
            net_closed_pnl(2, 50, 52, .0005) + net_closed_pnl(3, 50, 53, .0005))

    def test_research_metrics(self):
        result = summarize([5, -3, -4, 2, 0])
        self.assertEqual(result["net_pnl_usdt"], 0)
        self.assertEqual(result["max_realized_drawdown_usdt"], 7)
        self.assertEqual(result["win_rate_pct"], 40)
        self.assertEqual(result["closed_slices"], 5)
        self.assertIsNone(summarize([])["profit_factor"])


if __name__ == "__main__":
    unittest.main()
