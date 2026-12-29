"""Offline audits and monthly archive fixture checks."""
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

from core.perp_history import HOUR, START, END, midnight
from core.replay import synthetic_candles
from scripts.audit_btc import audit
from scripts.paired_study import combine, combined_metrics
from types import SimpleNamespace
from scripts.forward_btc import archive, forward, load_month, months


class AuditTests(unittest.TestCase):
    def test_decimal_reconstruction_and_sensitivity(self):
        bars = [replace(b, timestamp=START+i*HOUR) for i,b in enumerate(synthetic_candles(6000, 8))]
        rates = [.0001 if i%8 == 0 else 0 for i in range(len(bars))]
        result = audit(bars, rates, 800)
        self.assertGreater(len(result["trades"]), 2)
        self.assertEqual(len(result["sensitivity"]), 4)
        self.assertAlmostEqual(sum(t["net_pnl"] for t in result["trades"]), result["ending_balance"]-1000)
        self.assertAlmostEqual(result["sum_excluding_best"]+result["largest_net_trade"],
                               result["ending_balance"]-1000)


class PortfolioTests(unittest.TestCase):
    def test_drawdown_uses_synchronized_combined_equity(self):
        btc = {"equity_curve":[1100,950,1000], "trades":[]}
        eth = {"equity_curve":[900,1050,1000], "trades":[]}
        bars = [SimpleNamespace(timestamp=START+i*HOUR) for i in range(3)]
        self.assertEqual(combined_metrics(bars, btc, eth)["close_mark_drawdown_pct"], 0)

    def test_missing_marks_are_not_silently_truncated(self):
        with self.assertRaises(ValueError):
            combine({"equity_curve":[1000,1010]}, {"equity_curve":[1000]})

    def test_scaled_fills_and_returns_preserve_total_capital(self):
        trade = SimpleNamespace(net_pnl=40, fees=1, funding_paid=-.2, slippage_estimate=.5)
        btc = {"equity_curve":[1000,1040], "trades":[trade]}
        eth = {"equity_curve":[1000,1000], "trades":[]}
        bars = [SimpleNamespace(timestamp=START+i*HOUR) for i in range(2)]
        m = combined_metrics(bars, btc, eth)
        self.assertEqual(m["net_usdt"], 20)
        self.assertAlmostEqual(m["return_pct"], 2)
        self.assertEqual(m["fees"], .5)
        self.assertEqual(m["funding_paid"], -.1)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def make_zip(self, stem, data, member=None):
        path = self.folder / (stem+".zip")
        with ZipFile(path, "w", ZIP_DEFLATED) as z:
            z.writestr(member or stem+".csv", data)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        (self.folder / (path.name+".CHECKSUM")).write_text(digest+"  "+path.name)
        return path

    def make_month(self):
        timestamps = range(END, midnight("2026-06-01"), HOUR)
        self.make_zip("BTCUSDT-1h-2026-05", "open_time,open,high,low,close,volume,close_time,count\n"+
                      "".join(f"{t},100,101,99,100,10,{t+HOUR-1},100\n" for t in timestamps))
        self.make_zip("BTCUSDT-fundingRate-2026-05", "calc_time,funding_interval_hours,last_funding_rate\n"+
                      "".join(f"{t+5},8,0.0001\n" for t in timestamps[::8]))

    def test_month_alignment(self):
        self.make_month()
        manifest = {}
        bars, rates = load_month(self.folder, "2026-05", midnight("2026-06-01"), False, manifest)
        self.assertEqual(len(bars), 744)
        self.assertEqual(len(manifest), 2)
        self.assertEqual(sum(r != 0 for r in rates), 93)

    def test_offline_end_to_end_extension(self):
        self.make_month()
        bars = [replace(b, timestamp=END+(i-1000)*HOUR) for i,b in enumerate(synthetic_candles(1000))]
        with patch("scripts.forward_btc.load_history", return_value=(bars, [0]*len(bars))), \
             patch("scripts.forward_btc.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026,6,2,tzinfo=timezone.utc)
            result = forward(self.folder, "2026-05")
        self.assertEqual(result["new_hours"], 744)
        self.assertTrue(result["paper_research_only"])
        self.assertEqual(result["metrics"]["cash"]["return_pct"], 0)
        self.assertEqual(result["metrics"]["passive_long"]["trades"], 1)

    def test_checksum_mismatch_is_rejected(self):
        path = self.make_zip("archive", "text")
        path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Checksum"):
            archive(self.folder, path.name, False, {})

    def test_reject_unexpected_member(self):
        path = self.make_zip("archive", "text", member="../wrong.csv")
        with self.assertRaisesRegex(ValueError, "matching CSV"):
            archive(self.folder, path.name, False, {})

    def test_prior_or_partial_month_refused_and_year_rollover(self):
        now = datetime(2027, 2, 17, tzinfo=timezone.utc)
        for value in ("2026-04", "2027-02", "2027-03"):
            with self.assertRaises(ValueError):
                list(months(value, now))
        dates = list(months("2027-01", now))
        self.assertEqual(dates[-1], ("2027-01", midnight("2027-02-01")))


if __name__ == "__main__":
    unittest.main()
