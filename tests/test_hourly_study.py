"""Offline checks of historical data validation, funding and candidate selection."""
from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from core.hourly_study import (_events, block_range, monthly_returns, rolling_plan,
                                rules, run_plan, select)
from core.perp_history import (HOUR, PRICES, START, _checked_csv, parse_hourly)
from core.replay import Candle, ReplaySettings, replay, synthetic_candles


def candles(n):
    return [Candle(START + i*HOUR, 100, 100, 100, 100, 1) for i in range(n)]


class InputTests(unittest.TestCase):
    def setUp(self):
        self.prices = [dict(timestamp=c.timestamp, close_time=c.timestamp+HOUR-1,
                            open=100, high=100, low=100, close=100, volume=1, trades=1)
                       for c in candles(16)]
        self.funding = [dict(funding_time=START+i*HOUR+17, funding_interval_hours=8,
                             funding_rate=-.00005) for i in (0, 8)]

    def parse(self):
        return parse_hourly(self.prices, self.funding, START, START+16*HOUR)

    def test_events_snap_to_utc_boundary_once(self):
        bars, rates = self.parse()
        self.assertEqual(bars, candles(16))
        self.assertEqual(rates, ([-.00005] + [0]*7)*2)

    def test_bad_close_or_missing_hour_rejected(self):
        self.prices[-1]["close_time"] += 1
        with self.assertRaises(ValueError):
            self.parse()
        self.prices.pop()
        with self.assertRaises(ValueError):
            self.parse()

    def test_inconsistent_empty_hour_rejected(self):
        self.prices[3]["volume"] = 0
        with self.assertRaises(ValueError):
            self.parse()

    def test_missing_duplicate_late_and_invalid_funding_rejected(self):
        good = self.funding.copy()
        for rows in (good[:1], good + good[-1:], good[::-1],
                     [good[0], dict(good[1], funding_rate="nan")],
                     [good[0], dict(good[1], funding_time=START+8*HOUR+1001)]):
            self.funding = rows
            with self.assertRaises(ValueError):
                self.parse()

    def test_wrong_digest_does_not_overwrite_local_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)/PRICES
            path.write_bytes(b"existing")
            with self.assertRaisesRegex(ValueError, "checksum"):
                _checked_csv(path.parent, PRICES, True)
            self.assertEqual(path.read_bytes(), b"existing")


class FundingTests(unittest.TestCase):
    config = ReplaySettings(fee_bps=0, slippage_bps=0, use_barriers=False)

    def test_only_carried_position_pays_signed_funding_on_open_notional(self):
        bars = candles(3)
        bars[2] = replace(bars[2], open=110, high=110)
        for side in (-1, 1):
            for rate in (-.001, .001):
                result = replay(bars, [side, 0, 0], self.config, funding_rates=[0, .1, rate])
                cost = side*110*rate
                self.assertAlmostEqual(result["metrics"]["funding_paid"], cost)
                self.assertAlmostEqual(result["trades"][0]["net_pnl"], -cost)
                self.assertAlmostEqual(result["metrics"]["ending_balance"], 1000-cost)

    def test_costs_and_funding_are_not_double_counted(self):
        result = replay(candles(5), [1]*5, ReplaySettings(funding_stress_bps_per_bar=1),
                        funding_rates=[0, 0, .001, 0, 0])
        t = result["trades"][0]
        self.assertAlmostEqual(t["net_pnl"], -t["slippage_estimate"] - t["fees"]
                               - t["funding_paid"] - t["funding_stress"])
        self.assertAlmostEqual(t["net_pnl"], result["metrics"]["net_pnl"])

    def test_cannot_enter_during_or_immediately_after_zero_volume(self):
        bars = candles(4)
        bars[1] = replace(bars[1], volume=0)
        result = replay(bars, [1]*4, self.config)
        self.assertEqual(result["trades"][0]["entry_index"], 3)

    def test_time_exit_waits_for_volume_and_cannot_force_flat_on_empty_bar(self):
        bars = candles(4)
        bars[2] = replace(bars[2], volume=0)
        result = replay(bars, [1]*4, replace(self.config, max_bars=2))
        self.assertEqual(result["trades"][0]["exit_index"], 3)
        with self.assertRaises(ValueError):
            replay(bars, [1]*4, self.config, end=3)

    def test_misaligned_or_nonfinite_funding_rejected(self):
        for rates in ([1], [0, 0, math.nan]):
            with self.assertRaises(ValueError):
                replay(candles(3), [1]*3, self.config, funding_rates=rates)


class StudyTests(unittest.TestCase):
    def setUp(self):
        self.bars = [replace(b, timestamp=START+i*HOUR)
                     for i,b in enumerate(synthetic_candles(2100, seed=7))]

    def test_signal_transitions_and_spacing(self):
        self.assertEqual(_events([1,1,0,1,0,1,-1,0,-1], 4), [1,0,0,0,0,1,0,0,0])

    def test_all_entry_rules_prefix_causal(self):
        full = rules(self.bars)
        for end in (500, 777, 1400):
            prefix = rules(self.bars[:end])
            for k, (values, _) in full.items():
                self.assertEqual(values[:end], prefix[k][0], k)

    def test_rolling_selection_ignores_future_prices_and_rates(self):
        original = rolling_plan(self.bars, [0]*2100, rules(self.bars), 1000, 2100, False)
        revised = self.bars[:1000] + candles(2100)[1000:]
        new_rates = [0]*1000+[.01]*1100
        other = rolling_plan(revised, new_rates, rules(revised), 1000, 2100, False)
        self.assertEqual(original[0], other[0])
        self.assertEqual(original[-1][1], 2100)

    def test_rolling_abstention_until_history_available(self):
        plan = rolling_plan(self.bars, [0]*2100, rules(self.bars), 744, 2100, True)
        self.assertEqual(plan, [(744, 2100, "cash")])

    def test_compounded_fold_conservation_and_monthly_returns(self):
        entries = rules(self.bars)
        plan = [(700, 1000, "ema_baseline"), (1000, 1500, "cash"), (1500, 2100, "mtf_swing")]
        result = run_plan(self.bars, [.00001]*2100, entries, plan)
        monthly = monthly_returns(self.bars[700:], result["equity_curve"], 1000)
        self.assertAlmostEqual(math.prod(1+r/100 for r in monthly.values())*1000,
                               result["metrics"]["ending_balance"])
        self.assertAlmostEqual(sum(t.net_pnl for t in result["trades"]), result["metrics"]["net_pnl"])
        self.assertEqual(block_range(monthly), block_range(monthly))
        self.assertEqual(len(result["equity_curve"]), 1400)

    def test_no_selection_for_weak_cost_stress_or_small_sample(self):
        good = dict(trades=20, return_pct=1, double_cost_return_pct=.1)
        dev = {"a": good, "b": dict(good, trades=12), "cash":good}
        val = {"a": dict(good, double_cost_return_pct=-.1), "b": good, "cash":good}
        self.assertEqual(select(dev, val), "cash")
        val["a"] = good
        self.assertEqual(select(dev, val), "a")


if __name__ == "__main__":
    unittest.main()
