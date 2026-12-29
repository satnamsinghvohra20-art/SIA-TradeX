"""Reproducible inputs for the BTCUSDT hourly perpetual-futures study."""
from __future__ import annotations

import csv
import hashlib
import io
import math
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

from core.replay import Candle, validate_candles

HOUR = 3_600_000
FUNDING_INTERVAL = 8 * HOUR
REVISION = "5cce3a404471d10a405354239ccff6c6869ee5f6"
SOURCE = (f"https://raw.githubusercontent.com/wrightpt/proxmox-k8s-public/{REVISION}/"
          "services/xmr-market-data/seed-data/binance_perp/")
PRICES = "BTCUSDT_OHLCV_1h.csv"
RATES = "BTCUSDT_funding.csv"
DIGESTS = {
    PRICES: "a7e4a61d50edf0354dcd8cd92d26f17b4352b81c871ec0e183cadd3b2026c55c",
    RATES: "fe9a6e7a56a4da24d08df705cefcc042039422cd01c95ffb89dae53fd90b9db7",
}


def midnight(day: str) -> int:
    return int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


START = midnight("2022-01-01")
END = midnight("2026-05-01")


def _checked_csv(folder: Path, filename: str, download: bool):
    path = folder / filename
    if path.exists():
        raw = path.read_bytes()
    elif download:
        with urlopen(SOURCE + filename, timeout=60) as response:
            raw = response.read(10_000_001)
    else:
        raise FileNotFoundError(f"{path} missing. Use --download to fetch the pinned public CSVs.")
    if hashlib.sha256(raw).hexdigest() != DIGESTS[filename]:
        raise ValueError(f"Unexpected checksum for {filename}. No file will be replaced.")
    if download and not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as f:
            f.write(raw)
    return csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))


def parse_hourly(prices, funding, start, end):
    """Require full coverage. Preserve the no-trade hour without imputing fills."""
    if start % FUNDING_INTERVAL or end % FUNDING_INTERVAL or start >= end:
        raise ValueError("Expected an increasing funding-aligned time window")
    bars = []
    for row in prices:
        t = int(row["timestamp"])
        if start <= t < end:
            if t % HOUR or int(row["close_time"]) != t + HOUR - 1:
                raise ValueError("Unaligned hourly candle or wrong close time")
            bar = Candle(t, *(float(row[k]) for k in ("open", "high", "low", "close", "volume")))
            if bar.volume == 0 and (bar.high != bar.low or int(row["trades"]) != 0):
                raise ValueError("Inconsistent zero-volume bar")
            bars.append(bar)
    if (validate_candles(bars) != HOUR or bars[0].timestamp != start
            or bars[-1].timestamp != end - HOUR):
        raise ValueError("Hourly window has insufficient coverage")
    rates = [0.0] * len(bars)
    expected = start
    for row in funding:
        t = int(row["funding_time"])
        if start <= t < end:
            # Source event stamps can trail the scheduled boundary by milliseconds.
            rate = float(row["funding_rate"])
            if (not 0 <= t - expected <= 1000 or int(row["funding_interval_hours"]) != 8
                    or not math.isfinite(rate) or abs(rate) >= 1):
                raise ValueError("Unexpected funding event, interval or rate")
            rates[(expected - start) // HOUR] = rate
            expected += FUNDING_INTERVAL
    if expected != end:
        raise ValueError("Incomplete funding history")
    return bars, rates


def load_history(folder: Path, download=False, end=END):
    if end > END:
        raise ValueError("Study stops at the last complete funding month")
    return parse_hourly(_checked_csv(folder, PRICES, download),
                        _checked_csv(folder, RATES, download), START, end)
