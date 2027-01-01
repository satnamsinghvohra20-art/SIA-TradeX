"""Extend the frozen BTC study with new complete Binance Vision months.

Public historical archives only. No API keys, live quotes, account or orders.
The experiment starts flat on May 1, 2026 and runs through the requested month.
"""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile

from core.hourly_study import PERIODS, evaluate, rolling_plan, rules
from core.perp_history import END, HOUR, load_history, midnight, parse_hourly
from scripts.audit_btc import audit

PUBLIC = "https://data.binance.vision/data/futures/um/monthly/"
MAX_BYTES = 2_000_000


def months(through, now):
    last = datetime.strptime(through, "%Y-%m").replace(tzinfo=timezone.utc)
    current = now.astimezone(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    first = datetime.fromtimestamp(END/1000, timezone.utc)
    if not first <= last < current:
        raise ValueError("Use a completed UTC month from 2026-05 onward")
    while first <= last:
        following = first.replace(year=first.year + (first.month == 12), month=first.month % 12 + 1)
        yield first.strftime("%Y-%m"), int(following.timestamp()*1000)
        first = following


def _read_public(url, limit):
    with urlopen(url, timeout=45) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Archive or checksum exceeds size limit")
    return data


def archive(folder, relative_path, download, manifest):
    filename = relative_path.split("/")[-1]
    path = folder / filename
    check = folder / (filename + ".CHECKSUM")
    if path.exists() and check.exists():
        if path.stat().st_size > MAX_BYTES or check.stat().st_size > 512:
            raise ValueError("Oversized cached input")
        data, checksum = path.read_bytes(), check.read_bytes()
    elif path.exists() or check.exists():
        raise ValueError(f"Incomplete archive/checksum pair for {filename}")
    elif download:
        checksum = _read_public(PUBLIC + relative_path + ".CHECKSUM", 512)
        data = _read_public(PUBLIC + relative_path, MAX_BYTES)
    else:
        raise FileNotFoundError(f"Missing {filename} and checksum. Use --download for public files.")
    digest = hashlib.sha256(data).hexdigest()
    parts = checksum.decode("ascii").split()
    if (len(parts) != 2 or parts[0].lower() != digest
            or parts[1].lstrip("*").split("/")[-1] != filename):
        raise ValueError(f"Checksum mismatch for {filename}")
    with ZipFile(io.BytesIO(data)) as archive_file:
        if archive_file.namelist() != [path.stem + ".csv"]:
            raise ValueError("Expected only the matching CSV in the archive")
        member = archive_file.infolist()[0]
        if member.file_size > MAX_BYTES:
            raise ValueError("Uncompressed CSV exceeds size limit")
        text = archive_file.read(member).decode("utf-8-sig")
    if download and not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as file:
            file.write(data)
        with check.open("xb") as file:
            file.write(checksum)
    manifest[filename] = digest
    return csv.DictReader(io.StringIO(text))


def load_month(folder, month, end, download, manifest, symbol="BTCUSDT"):
    if symbol not in ("BTCUSDT", "ETHUSDT", "LTCUSDT", "SOLUSDT") or datetime.strptime(month, "%Y-%m").strftime("%Y-%m") != month:
        raise ValueError("Unexpected market or archive month")
    candles = archive(folder, f"klines/{symbol}/1h/{symbol}-1h-{month}.zip", download, manifest)
    rates = archive(folder, f"fundingRate/{symbol}/{symbol}-fundingRate-{month}.zip", download, manifest)
    prices = (dict(row, timestamp=row["open_time"], trades=row["count"]) for row in candles)
    funding = (dict(row, funding_time=row["calc_time"], funding_rate=row["last_funding_rate"])
               for row in rates)
    return parse_hourly(prices, funding, midnight(month+"-01"), end)


def compare_period(bars, rates, entries, first):
    """All frozen rules. Rolling selections use only trailing observations."""
    if not 0 < first < len(bars):
        raise ValueError("Evaluation period outside supplied data")
    rows = {k: evaluate(bars, rates, entries, [(first, len(bars), k)]) for k in entries}
    plans = {}
    for name, robust in (("rolling_original", False), ("rolling_cautious", True)):
        plan = rolling_plan(bars, rates, entries, first, len(bars), robust)
        plans[name] = plan
        rows[name] = evaluate(bars, rates, entries, plan)
    return {"metrics": rows, "rolling_plans": plans, "independent_check": audit(bars, rates, first)}


def forward(folder, through, download=False):
    windows = list(months(through, datetime.now(timezone.utc)))
    bars, rates = load_history(folder, download)
    first = len(bars)
    manifest = {}
    for month, end in windows:
        new_bars, new_rates = load_month(folder, month, end, download, manifest)
        bars.extend(new_bars)
        rates.extend(new_rates)
    entries = rules(bars)
    report = {"first_month": "2026-05", "last_month": through, "new_hours": len(bars)-first,
              "sha256": manifest, "paper_research_only": True,
              **compare_period(bars, rates, entries, first)}
    # Separately show an uninterrupted run without flattening at April 30.
    initial_test = (PERIODS["test"][0] - bars[0].timestamp)//HOUR
    if initial_test > 0:
        report["continuous_from_2025"] = compare_period(bars, rates, entries, initial_test)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path(".research-data"))
    parser.add_argument("--through", required=True, help="Last complete month, YYYY-MM")
    parser.add_argument("--download", action="store_true", help="Fetch missing public files and their checksums")
    args = parser.parse_args()
    try:
        print(json.dumps(forward(args.data_dir, args.through, args.download), indent=2, allow_nan=False))
    except (ValueError, OSError, KeyError, BadZipFile) as exc:
        parser.error(str(exc))
