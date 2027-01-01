"""Offline regression checks for the expanded historical comparison."""

import unittest
from dataclasses import replace

from core.breakout_model import HOUR
from core.replay import synthetic_candles
from scripts.strategy_lab import TEST, candidates, learned, rank
from tests.test_breakout_model import model, series


class StrategyLabTests(unittest.TestCase):
    def test_all_new_rules_are_prefix_stable(self):
        bars = [replace(b, timestamp=TEST + i * HOUR) for i, b in enumerate(synthetic_candles(2300))]
        models = [replace(model(), cutoff_ms=TEST)]
        shorter = candidates(bars[:1800], models)
        longer = candidates(bars, models)
        self.assertIn("channel_40d_short_7d", shorter)
        for k, (signals, _, _) in shorter.items():
            self.assertEqual(signals, longer[k][0][:1800], k)
        self.assertEqual(shorter["frozen_model"], shorter["quarterly_model"])

    def test_new_fit_is_available_at_fill_boundary_only(self):
        bars = series(1000)
        first = model(-1, -1)
        new = replace(model(), cutoff_ms=bars[901].timestamp)
        self.assertEqual(learned(bars, [first, new])[0][900], 1)
        later = replace(new, cutoff_ms=new.cutoff_ms + HOUR)
        self.assertEqual(learned(bars, [first, later])[0][900], 0)

    def test_balanced_rank_can_abstain_and_rejects_fragile_winner(self):
        good = {
            "return_pct": 3,
            "drawdown_pct": 1,
            "market_returns": {"a": 1, "b": 5},
            "double_cost_pct": 2,
            "hour_delay_pct": 1,
            "net_without_top_two_usdt": 4,
            "trades": 30,
        }
        fragile = dict(good, return_pct=8, hour_delay_pct=-2)
        self.assertIsNone(rank({"a": fragile})["balanced"])
        results = rank({"a": fragile, "b": good, "c": dict(good, return_pct=4, drawdown_pct=2)})
        self.assertEqual(results["highest_return"], "a")
        self.assertEqual(results["balanced"], "b")
