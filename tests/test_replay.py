"""Offline replay safety/regression tests; no credentials or network."""
import csv
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from core.replay import (
    Candle, Strategy, ReplaySettings, close_decisions, read_candles,
    replay, stress_fixed_selection, synthetic_candles, validate_candles,
    walk_forward,
)


def candle(i, o=100, h=101, l=99, c=100):
    return Candle(1_700_000_000_000 + i * 1000, o, h, l, c, 1)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.settings = ReplaySettings(allocation=.1, stop_pct=.02, target_pct=.04,
                                       fee_bps=0, slippage_bps=0, max_bars=10)

    def test_rejects_duplicates_missing_invalid_bars(self):
        for bars in (
            [candle(0), candle(0)], [candle(0), candle(1), candle(3)],
            [candle(0), candle(1, h=99)], [candle(0), candle(1, l=101)],
            [candle(0), replace(candle(1), volume=-1)],
            [candle(0), replace(candle(1), close=float("nan"))],
        ):
            with self.subTest(bars=bars):
                with self.assertRaises(ValueError):
                    validate_candles(bars)

    def test_csv_validation_and_ms_timestamp(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "candles.csv"
            with path.open("w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["timestamp", "open", "high", "low", "close", "volume"])
                for c in (candle(0), candle(1)):
                    writer.writerow([c.timestamp, c.open, c.high, c.low, c.close, c.volume])
            self.assertEqual(read_candles(path), [candle(0), candle(1)])
            text = path.read_text().replace("1700000000000", "1700000000")
            path.write_text(text)
            with self.assertRaisesRegex(ValueError, "milliseconds"):
                read_candles(path)

    def test_decision_enters_next_open_not_signal_close(self):
        bars = [candle(0), candle(1, 120, 121, 119, 120), candle(2, 120, 121, 119, 120)]
        result = replay(bars, [1, 0, 0], self.settings)
        t = result["trades"][0]
        self.assertEqual(t["entry_index"], 1)
        self.assertAlmostEqual(t["entry_price"], 120)
        self.assertEqual(t["exit_reason"], "segment_end")
        self.assertAlmostEqual(t["net_pnl"], 0)

    def test_no_signal_from_final_bar_can_enter(self):
        result = replay([candle(0), candle(1)], [0, 1], self.settings)
        self.assertEqual(result["metrics"]["trades"], 0)

    def test_both_barriers_stop_first_long_and_short(self):
        for side, expected_stop in [(1, 98), (-1, 102)]:
            with self.subTest(side=side):
                result = replay([candle(0), candle(1, 100, 106, 94, 100)],
                                [side, 0], self.settings)
                t = result["trades"][0]
                self.assertEqual(t["exit_reason"], "stop")
                self.assertEqual(t["exit_price"], expected_stop)
                self.assertLess(t["net_pnl"], 0)

    def test_gap_stop_fills_at_worse_open(self):
        bars = [candle(0), candle(1), candle(2, 90, 91, 89, 90)]
        t = replay(bars, [1, 0, 0], self.settings)["trades"][0]
        self.assertEqual(t["exit_reason"], "stop_gap")
        self.assertEqual(t["exit_price"], 90)

    def test_short_gap_stop_fills_at_worse_open(self):
        bars = [candle(0), candle(1), candle(2, 110, 111, 109, 110)]
        t = replay(bars, [-1, 0, 0], self.settings)["trades"][0]
        self.assertEqual(t["exit_reason"], "stop_gap")
        self.assertEqual(t["exit_price"], 110)

    def test_gap_target_does_not_assume_price_improvement(self):
        bars = [candle(0), candle(1), candle(2, 110, 111, 109, 110)]
        t = replay(bars, [1, 0, 0], self.settings)["trades"][0]
        self.assertEqual(t["exit_reason"], "target_gap")
        self.assertEqual(t["exit_price"], 104)

    def test_costs_in_both_directions(self):
        for side in (1, -1):
            with self.subTest(side=side):
                settings = replace(self.settings, fee_bps=5, slippage_bps=2,
                                   funding_stress_bps_per_bar=1)
                result = replay([candle(0), candle(1), candle(2)], [side, 0, 0], settings)
                t = result["trades"][0]
                self.assertLess(t["gross_pnl"], 0)
                self.assertGreater(t["fees"], 0)
                self.assertGreater(t["funding_stress"], 0)
                self.assertAlmostEqual(t["net_pnl"], t["gross_pnl"] - t["fees"] - t["funding_stress"])
                self.assertAlmostEqual(result["metrics"]["net_pnl"], t["net_pnl"])
                self.assertAlmostEqual(t["slippage_estimate"], -t["gross_pnl"])

    def test_closed_slice_drawdown_and_conservation(self):
        result = replay([candle(0), candle(1, 100, 101, 95, 96), candle(2)],
                        [1, 0, 0], self.settings)
        m = result["metrics"]
        self.assertAlmostEqual(m["net_pnl"], sum(t["net_pnl"] for t in result["trades"]))
        self.assertGreater(m["close_mark_drawdown_pct"], 0)

    def test_close_mark_drawdown_includes_open_position(self):
        settings = replace(self.settings, stop_pct=.10, target_pct=.10)
        bars = [candle(0), candle(1, 100, 100, 95, 95), candle(2, 95, 101, 95, 100)]
        m = replay(bars, [1, 0, 0], settings)["metrics"]
        self.assertAlmostEqual(m["net_pnl"], 0)
        self.assertGreater(m["close_mark_drawdown_pct"], 0)

    def test_time_exit_and_segment_flatten(self):
        bars = [candle(i) for i in range(4)]
        t = replay(bars, [1, 0, 0, 0], replace(self.settings, max_bars=1))["trades"][0]
        self.assertEqual((t["exit_index"], t["exit_reason"]), (1, "time"))
        t = replay(bars, [1, 0, 0, 0], self.settings, start=0, end=3)["trades"][0]
        self.assertEqual((t["exit_index"], t["exit_reason"]), (2, "segment_end"))

    def test_mtf_uses_only_completed_groups(self):
        # Timestamp zero is an aligned group start for the direct pure-data test.
        bars = [Candle(i * 1000, 100+i, 101+i, 99+i, 100+i, 1) for i in range(30)]
        decisions = close_decisions(bars, Strategy("mtf", 1, 2, False, 4))
        self.assertTrue(all(v == 0 for v in decisions[:23]))
        self.assertEqual(decisions[23], 1)

    def test_signal_prefix_causality(self):
        candles = synthetic_candles(1000, 3)
        strategy = Strategy("test", 12, 26, True, 4)
        full = close_decisions(candles, strategy)
        for end in (100, 305, 579, 999):
            self.assertEqual(full[:end], close_decisions(candles[:end], strategy))
        self.assertTrue(any(full))

    def test_walk_forward_future_mutation_does_not_change_first_training_selection(self):
        bars = synthetic_candles(1200)
        original = walk_forward(bars, ReplaySettings(), 600, 300)
        changed = bars[:600] + [
            replace(c, open=c.open*2, high=c.high*2, low=c.low*2, close=c.close*2)
            for c in bars[600:]]
        revised = walk_forward(changed, ReplaySettings(), 600, 300)
        self.assertEqual(original["folds"][0]["training"], revised["folds"][0]["training"])
        self.assertEqual(original["folds"][0]["selected_from_training"],
                         revised["folds"][0]["selected_from_training"])
        self.assertEqual(original["folds"][0]["train_end_exclusive"], 600)
        self.assertEqual(original["folds"][0]["test_start"], 600)

    def test_walk_forward_nonoverlap_and_abstention(self):
        bars = synthetic_candles(1203)
        result = walk_forward(bars, ReplaySettings(), 600, 300, min_training_trades=10000)
        self.assertEqual([(f["test_start"], f["test_end_exclusive"]) for f in result["folds"]],
                         [(600, 900), (900, 1200)])
        self.assertEqual(result["selected"]["test_trades"], 0)
        self.assertEqual(result["selected"]["test_net_pnl"], 0)
        self.assertEqual(result["ignored_trailing_bars"], 3)

    def test_stress_fixed_selection_no_retuning(self):
        bars = synthetic_candles()
        settings = ReplaySettings()
        result = walk_forward(bars, settings, 900, 300)
        # At identical costs stress reproduces the original out-of-sample aggregates.
        stress = stress_fixed_selection(bars, settings, result["folds"])
        self.assertEqual(stress["selected"], result["selected"])
        self.assertEqual(stress["baseline"], result["baseline"])

    def test_cli_labels_synthetic_and_costs(self):
        out = subprocess.check_output([sys.executable, "-m", "scripts.backtest_research",
                                       "--synthetic", "--synthetic-bars", "800",
                                       "--train-bars", "500", "--test-bars", "300"], text=True)
        report = json.loads(out)
        self.assertIn("FABRICATED", report["data"])
        self.assertIn("fixed_selection_stress_test", report)
        self.assertNotIn("selected_simulated_trades", report["folds"][0])


if __name__ == "__main__":
    unittest.main()
