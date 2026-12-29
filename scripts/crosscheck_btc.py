"""Compare selected BTC mirror months to official archives and transfer the rule to ETH."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import argparse
import json

from core.hourly_study import rules
from core.perp_history import HOUR, START, load_history, midnight
from scripts.forward_btc import compare_period, load_month


def month_end(month):
    d = datetime.strptime(month, "%Y-%m").replace(tzinfo=timezone.utc)
    return int(d.replace(year=d.year+(d.month==12), month=d.month%12+1).timestamp()*1000)


def compare(folder, download=False, workers=1):
    bars, rates = load_history(folder, download)
    spot_checks = {}
    hashes = {}
    for month in ("2022-01", "2024-10", "2025-01", "2026-04"):
        b, r = load_month(folder, month, month_end(month), download, hashes)
        i = (midnight(month+"-01")-START)//HOUR
        if b != bars[i:i+len(b)] or any(abs(x-y)>1e-12 for x,y in zip(r, rates[i:i+len(r)])):
            raise ValueError(f"Mirror differs from direct BTC archive for {month}")
        spot_checks[month] = {"hours": len(b), "funding_events": len(b)//8}

    months = ([f"2024-{month}" for month in range(10,13)] +
              [f"2025-{month:02d}" for month in range(1,13)] +
              [f"2026-{month:02d}" for month in range(1,12)])
    def fetch(month):
        manifest = {}
        data = load_month(folder, month, month_end(month), download, manifest, "ETHUSDT")
        return data, manifest

    eth, funding = [], []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for (eth_month, fund_month), manifest in pool.map(fetch, months):
            eth.extend(eth_month)
            funding.extend(fund_month)
            hashes.update(manifest)
    # No re-selection on ETH. Use three months of prior history for initialization.
    first = (midnight("2025-01-01") - eth[0].timestamp)//HOUR
    entries = rules(eth)
    split = (midnight("2026-05-01") - eth[0].timestamp)//HOUR
    original = rules(eth[:split])
    return {"btc_mirror_checks": spot_checks, "sha256": hashes, "market": "ETHUSDT perpetual",
            "hours": len(eth), "warmup_hours": first, "funding_events": len(funding)//8,
            "zero_volume_hours": sum(b.volume == 0 for b in eth),
            "window": "2025-01-01 through 2026-11-30 UTC",
            "original_to_april": compare_period(eth[:split], funding[:split], original, first),
            "may_to_november": compare_period(eth, funding, entries, split),
            "continuous_from_2025": compare_period(eth, funding, entries, first)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path(".research-data"))
    parser.add_argument("--download", action="store_true", help="Download missing public archives")
    parser.add_argument("--workers", type=int, default=1, choices=range(1, 5))
    args = parser.parse_args()
    print(json.dumps(compare(args.data_dir, args.download, args.workers), indent=2, allow_nan=False))
