import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from core.replay import read_candles
from scripts.import_futures_candles import load_archives, write_csv


def row(start, interval=300000):
    return f"{start},100,101,99,100.5,2,{start+interval-1},200,2,1,100,0\n"


class ImportTests(unittest.TestCase):
    def test_archive_and_csv_normalization(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            first = root / "BTCUSDT-5m-2023-11-14.zip"
            second = root / "BTCUSDT-5m-2023-11-15.csv"
            start = 1699999800000
            with ZipFile(first, "w") as z:
                z.writestr(first.stem+".csv", row(start))
            second.write_text("open_time,open,high,low,close,volume,close_time,q,count,taker_base,taker_quote,ignore\n"+
                              row(start+300000))
            candles = load_archives([second, first], "BTCUSDT", "5m")
            self.assertEqual(len(candles), 2)
            self.assertEqual(candles[0].timestamp, start)
            out = root / "normalized.csv"
            write_csv(candles, out)
            self.assertEqual(read_candles(out), candles)
            with self.assertRaises(FileExistsError):
                write_csv(candles, out)

    def test_rejects_wrong_symbol_and_nonmatching_archive_member(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "BTCUSDT-5m-2023-11.zip"
            with ZipFile(f, "w") as z:
                z.writestr("../untrusted.csv", row(1699999800000))
            with self.assertRaisesRegex(ValueError, "filename"):
                load_archives([f], "ETHUSDT", "5m")
            with self.assertRaisesRegex(ValueError, "matching"):
                load_archives([f], "BTCUSDT", "5m")

    def test_rejects_incomplete_and_overlapping(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "BTCUSDT-5m-2023-11.csv"
            start = 1699999800000
            f.write_text(row(start)+row(start))
            with self.assertRaises(ValueError):
                load_archives([f], "BTCUSDT", "5m")
            f.write_text(row(start)+row(start+300000))
            with self.assertRaisesRegex(ValueError, "incomplete"):
                load_archives([f], "BTCUSDT", "5m", now_ms=start+300001)

    def test_rejects_wrong_interval(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "BTCUSDT-5m-2023-11.csv"
            f.write_text(row(1699999800000, 60000)+row(1699999860000, 60000))
            with self.assertRaisesRegex(ValueError, "timestamps"):
                load_archives([f], "BTCUSDT", "5m")


if __name__ == "__main__":
    unittest.main()
