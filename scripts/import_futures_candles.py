"""Normalize local Binance USD-M futures kline CSV/ZIP archives for replay.

No network, account, exchange API key, archive extraction or order access.
See https://github.com/binance/binance-public-data for the documented format.
"""
import argparse
import csv
import io
import re
from pathlib import Path
from time import time
from zipfile import BadZipFile, ZipFile

from core.replay import Candle, validate_candles


_INTERVALS = {
    **{f"{n}m": n * 60000 for n in (1, 3, 5, 15, 30)},
    **{f"{n}h": n * 3600000 for n in (1, 2, 4, 6, 8, 12)},
    "1d": 86400000,
}
_MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
_MAX_CANDLES = 2_000_000


def _rows(stream, expected_interval, now_ms):
    for line_no, row in enumerate(csv.reader(stream), 1):
        if line_no == 1 and row and row[0].strip().lower().replace(" ", "_") in ("open_time", "opentime"):
            continue
        if len(row) != 12:
            raise ValueError(f"Expected 12 futures kline columns at row {line_no}")
        try:
            start, close = int(row[0]), int(row[6])
            if (start < 100_000_000_000 or start % expected_interval != 0
                    or close >= now_ms or close != start + expected_interval - 1):
                raise ValueError("Invalid, incomplete or non-millisecond candle timestamps")
            yield Candle(start, *(float(v) for v in row[1:6]))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid archive candle at row {line_no}: {exc}") from exc


def load_archives(paths, symbol, interval, now_ms=None):
    if not re.fullmatch(r"[A-Z0-9]{2,24}", symbol):
        raise ValueError("Supply an exact uppercase futures symbol")
    if interval not in _INTERVALS:
        raise ValueError("Unsupported fixed-duration interval")
    expected = _INTERVALS[interval]
    now_ms = int(time() * 1000) if now_ms is None else now_ms
    result = []
    for path in paths:
        path = Path(path)
        if path.suffix.lower() not in (".zip", ".csv") or not re.fullmatch(
            re.escape(f"{symbol}-{interval}-") + r"\d{4}-\d{2}(?:-\d{2})?", path.stem
        ):
            raise ValueError("Archive filename must match the specified symbol and interval")
        if path.stat().st_size > _MAX_ARCHIVE_BYTES:
            raise ValueError("Archive exceeds offline import size cap")
        if path.suffix.lower() == ".zip":
            with ZipFile(path) as archive:
                members = [m for m in archive.infolist() if not m.is_dir()]
                if len(members) != 1 or members[0].filename != path.stem + ".csv":
                    raise ValueError("ZIP must contain exactly the matching kline CSV")
                if members[0].file_size > _MAX_ARCHIVE_BYTES:
                    raise ValueError("Uncompressed archive exceeds import size cap")
                with archive.open(members[0]) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
                    for c in _rows(stream, expected, now_ms):
                        result.append(c)
                        if len(result) > _MAX_CANDLES:
                            raise ValueError("Too many candles; choose a smaller research period")
        else:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                for c in _rows(stream, expected, now_ms):
                    result.append(c)
                    if len(result) > _MAX_CANDLES:
                        raise ValueError("Too many candles; choose a smaller research period")
    result.sort(key=lambda c: c.timestamp)
    if validate_candles(result) != expected:
        raise ValueError("Combined archives do not match the requested interval")
    return result


def write_csv(candles, output):
    # Never overwrite an existing user dataset.
    with Path(output).open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("timestamp", "open", "high", "low", "close", "volume"))
        for c in candles:
            writer.writerow((c.timestamp, c.open, c.high, c.low, c.close, c.volume))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--interval", required=True, choices=tuple(_INTERVALS))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("archives", nargs="+", type=Path)
    args = parser.parse_args()
    try:
        candles = load_archives(args.archives, args.symbol, args.interval)
        write_csv(candles, args.output)
    except (OSError, ValueError, BadZipFile) as exc:
        parser.error(str(exc))
    print(f"Validated {len(candles)} {args.symbol} {args.interval} candles and wrote {args.output}.")
    print("Archive filenames and shape were checked, not authenticity; use authorized source data.")


if __name__ == "__main__":
    main()
