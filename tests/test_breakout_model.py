"""Offline model, chronological boundaries, shadow state, and saved results."""

import hashlib
import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from core.breakout_model import (
    FEATURES,
    HORIZON,
    MIN_EDGE,
    MODEL_PATH,
    VERSION,
    Example,
    Model,
    breakout_events,
    features,
    fit,
    plan,
    training_rows,
)
from core.hourly_study import SLOW, SWING, rules
from core.perp_history import HOUR, START, midnight
from core.replay import Candle, _replay_segment, synthetic_candles
from core.shadow import observe, read_shadow
from scripts.forward_breakout import api_month, check_dashboard
from scripts.train_breakout import FINAL

DOCS = MODEL_PATH.parents[1] / "docs"
N = len(FEATURES)


def series(count, event=900, side=1):
    result = []
    for i in range(count):
        close = 100 if i < event else 100 + side * 2
        opening = 100 if i == event else close
        result.append(
            Candle(
                START + i * HOUR, opening, max(opening, close) + 0.5, min(opening, close) - 0.5, close, 1
            )
        )
    return result


def model(short=1, long=2):
    return Model(
        VERSION,
        list(FEATURES),
        START + 600 * HOUR,
        100,
        [0] * N,
        [100] * N,
        [short, long],
        [[0.0, 0.0] for _ in FEATURES],
    )


def view(bars, m=None):
    return observe("BTCUSDT", bars, m or model(), bars[-1].timestamp + HOUR)


class ModelTests(unittest.TestCase):
    def test_events_match_original_and_only_use_past(self):
        bars = [replace(c, timestamp=START + i * HOUR) for i, c in enumerate(synthetic_candles(2000))]
        got = breakout_events(bars)
        self.assertEqual(got, rules(bars)["breakout_20d"][0])
        self.assertEqual(got[:1156], breakout_events(bars[:1156]))
        self.assertTrue(any(got))
        bars = series(1200)
        self.assertEqual(features(bars, 900, 1).tolist(), features(bars[:901], 900, 1).tolist())
        self.assertEqual(plan(bars, model(), 601)[0][:901], plan(bars[:901], model(), 601)[0])

    def test_fit_purge_and_future_data_cannot_affect_labels(self):
        bars = series(1450)
        rates = [0.0] * len(bars)
        cutoff = START + 1300 * HOUR
        rows = training_rows("BTCUSDT", bars, rates, cutoff)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].label_end_ms, START + (901 + HORIZON) * HOUR)
        self.assertEqual(training_rows("BTCUSDT", bars, rates, rows[0].label_end_ms), [])
        bars[1325] = replace(bars[1325], close=float("nan"))
        rates[1300] = float("nan")
        self.assertEqual(rows, training_rows("BTCUSDT", bars, rates, cutoff))
        rates[902] = 0.0001
        new = training_rows("BTCUSDT", bars, rates, cutoff)
        self.assertLess(new[0].y[0], rows[0].y[0])

    def test_invalid_or_unmatured_training_inputs_refused(self):
        bars = series(1300)
        for sym, rates in (
            ("LTCUSDT", [0.0] * 1300),
            ("BTCUSDT", [0.0] * 1299),
            ("BTCUSDT", [float("inf")] * 1300),
        ):
            with self.assertRaises(ValueError):
                training_rows(sym, bars, rates, START + 1300 * HOUR)
        row = Example("BTCUSDT", START, START + 337 * HOUR, (0,) * N, (1, 2))
        with self.assertRaises(ValueError):
            fit([row] * 49, FINAL)
        with self.assertRaises(ValueError):
            fit([row] * 50, row.label_end_ms)
        with self.assertRaises(ValueError):
            fit([replace(row, y=(float("nan"), 0))] * 50, FINAL)
        with self.assertRaises(ValueError):
            plan(bars, model(), 599)

    def test_deterministic_fit_preserves_effect_sign(self):
        rows = [
            Example(
                "ETHUSDT",
                START + i * HOUR,
                START + (i + 337) * HOUR,
                (i,) + (0,) * (N - 1),
                (i / 100, 0),
            )
            for i in range(70)
        ]
        a = fit(rows, FINAL)
        self.assertEqual(a, fit(rows, FINAL))
        score = a.score(rows[-1].x)
        self.assertEqual(score["profile"], "shorter")
        self.assertGreater(score["effects_pct"]["direction"], 0)

    def test_hurdle_outlier_and_artifact_validation(self):
        self.assertIsNone(model(MIN_EDGE, 0).score([0] * N)["profile"])
        self.assertIsNone(model().score([601] * N)["profile"])
        self.assertEqual(model().score([0] * N)["profile"], "longer")
        for bad in (
            {"scale": [0] * N},
            {"version": "v0"},
            {"weights": []},
            {"center": [float("nan")] * N},
            {"columns": list(reversed(FEATURES))},
        ):
            with self.assertRaises(ValueError):
                replace(model(), **bad)
        with self.assertRaises(ValueError):
            model().score([float("inf")] * N)


class ShadowTests(unittest.TestCase):
    def test_partial_candle_ignored_then_entry_hold_and_exit(self):
        bars = series(903)
        partial = observe("BTCUSDT", bars[:901], model(), START + 900 * HOUR + 123)
        self.assertEqual(partial["action"], "WAIT")
        entry = view(bars[:901])
        self.assertEqual((entry["action"], entry["direction"]), ("PAPER ENTRY", "LONG"))
        self.assertNotIn("entry", entry)
        held = view(bars[:902])
        self.assertEqual(held["action"], "HOLD")
        self.assertAlmostEqual(held["stop"], 102 * 1.0002 * 0.96)
        self.assertEqual(held["decision"], entry["decision"])
        bars[-1] = replace(bars[-1], low=92, high=125)
        self.assertEqual(view(bars)["action"], "EXIT")
        self.assertEqual(view(bars)["exit"]["reason"], "stop")

    def test_short_wait_and_expiry(self):
        bars = series(1069, side=-1)
        self.assertEqual(view(bars[:901])["direction"], "SHORT")
        refused = view(bars[:901], model(-1, 0))
        self.assertEqual(refused["action"], "WAIT")
        self.assertIn("small", refused["reason"])
        self.assertEqual(view(bars, model(2, 1))["exit"]["reason"], "time")
        self.assertEqual(view(bars)["action"], "HOLD")
        self.assertGreater(view(bars)["stop"], view(bars)["entry"])

    def test_later_signal_cannot_change_locked_profile(self):
        bars = series(910, event=999)
        signals = [0] * len(bars)
        signals[600] = signals[650] = signals[775] = 1
        out = _replay_segment(
            bars,
            signals,
            SLOW,
            601,
            len(bars),
            exit_profiles={600: SWING, 650: SLOW, 775: SLOW},
            flatten_end=False,
        )
        self.assertEqual(len(out["trades"]), 1)
        self.assertEqual(out["trades"][0]["exit_index"], 768)
        self.assertEqual(out["open_position"]["index"], 776)
        self.assertAlmostEqual(out["open_position"]["target"], 100 * 1.0002 * 1.12)

    def test_gaps_staleness_zero_volume_and_untrained_markets(self):
        bars = series(950)
        now = START + 950 * HOUR
        for bad in (
            bars[:-1],
            bars[200:],
            bars[:590] + bars[591:],
            bars + [bars[1]],
            bars[:-1] + [replace(bars[-1], volume=0)],
            bars + [replace(bars[-1], timestamp=now + HOUR)],
        ):
            with self.assertRaises(ValueError):
                observe("BTCUSDT", bad, model(), now)
        with self.assertRaises(ValueError):
            observe("LTCUSDT", bars, model(), now)
        with self.assertRaises(ValueError):
            observe("BTCUSDT", bars, Model.load(), now)

    def test_model_failure_skips_requests_and_market_failure_is_isolated(self):
        m = Mock()
        now = FINAL + 900 * HOUR
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text('{"version":"oops"}')
            self.assertIn("WAIT", read_shadow(m, now, path)["message"])
        m.klines.assert_not_called()
        m.klines.side_effect = [
            TimeoutError("private error"),
            [
                {
                    "time": FINAL + i * HOUR,
                    "open": 100,
                    "high": 101,
                    "low": 99,
                    "close": 100,
                    "volume": 1,
                }
                for i in range(900)
            ],
        ]
        result = read_shadow(m, now + 100)
        self.assertNotIn("private error", json.dumps(result))
        self.assertNotIn("as_of", result["markets"][0])
        self.assertIn("as_of", result["markets"][1])
        self.assertEqual(result["expires_ms"], now + HOUR)
        m.klines.assert_called_with("ETHUSDT", "1h", limit=1000, end_time=now - 1)


class SavedRunTests(unittest.TestCase):
    def test_report_matches_model_and_existing_audited_rule(self):
        report = json.loads((DOCS / "model_evaluation.json").read_text())
        paired = json.loads((DOCS / "paired_results.json").read_text())
        artifact = Model.load()
        self.assertEqual(artifact.cutoff_ms, FINAL)
        self.assertEqual(report["shadow_refit"]["n"], artifact.n)
        self.assertLess(report["frozen_fit"]["n"], artifact.n)
        self.assertFalse(report["all_checks_passed"])
        base = report["test_2025_01_to_2026_11"]["original_breakout"]["paired"]
        for key in ("net_usdt", "trades", "fees", "funding_paid", "close_mark_drawdown_pct"):
            self.assertAlmostEqual(base[key], paired["ranking"]["breakout_20d"][key])

    def test_forward_ledger_matches_saved_refit(self):
        report = json.loads((DOCS / "model_forward.json").read_text())
        digest = hashlib.sha256(MODEL_PATH.read_text().encode()).hexdigest()
        self.assertEqual(report["model_sha256"], digest)
        for row in report["panel_checks"].values():
            self.assertEqual(row["hours"], sum(row["actions"].values()))
            self.assertEqual(row["differences"], 0)
        trades = report["trained_trades"]
        paired = report["results"]["trained_filter"]["paired"]
        self.assertEqual(paired["trades"], len(trades))
        self.assertAlmostEqual(sum(t["net_usdt_paired"] for t in trades), paired["net_usdt"])
        for t in trades:
            self.assertLessEqual(report["from"], t["entry_hour"])
            self.assertLessEqual(t["entry_hour"], t["exit_hour"])
            self.assertLess(t["exit_hour"], report["until_exclusive"])

    def test_panel_comparison_detects_missing_expected_trades(self):
        bars = series(1030, event=1020)
        signals, exits, _ = plan(bars, model(), 1000)
        replayed = _replay_segment(bars, signals, SLOW, 1000, len(bars), exit_profiles=exits)
        from core.replay import ClosedTrade

        trades = [ClosedTrade(**row) for row in replayed["trades"]]
        check = check_dashboard("BTCUSDT", bars, model(), 1000, trades)
        self.assertEqual(check["differences"], 0)
        self.assertEqual(check["actions"]["PAPER ENTRY"], 1)
        self.assertGreater(check_dashboard("BTCUSDT", bars, model(), 1000, [])["differences"], 0)

    def test_forward_inputs_require_complete_funding_and_correct_market(self):
        end = midnight("2027-01-01")
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            candles = [
                [FINAL + i * HOUR, 100, 101, 99, 100, 20, FINAL + (i + 1) * HOUR - 1, 0, 1]
                for i in range(744)
            ]
            (folder / "BTCUSDT-klines-2026-12.json").write_text(json.dumps(candles))
            path = folder / "BTCUSDT-fundingRate-2026-12.json"
            rows = [
                {"symbol": "BTCUSDT", "fundingTime": FINAL + i * 8 * HOUR, "fundingRate": 0.0001}
                for i in range(93)
            ]
            path.write_text(json.dumps(rows))
            bars, rates = api_month(folder, "BTCUSDT", "2026-12", end, False, {})
            self.assertEqual((len(bars), sum(bool(r) for r in rates)), (744, 93))
            for bad in (rows[:-1], rows[::-1], rows[1:] + [dict(rows[0], symbol="ETHUSDT")]):
                path.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):
                    api_month(folder, "BTCUSDT", "2026-12", end, False, {})
