"""Run a pinned BTCUSDT hourly perpetual-futures experiment without credentials."""
import argparse
import json
from pathlib import Path

from core.hourly_study import PERIODS, study
from core.perp_history import DIGESTS, SOURCE, load_history


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path(".research-data"))
    parser.add_argument("--download", action="store_true", help="Fetch missing public CSVs and verify their checksums")
    parser.add_argument("--through", choices=tuple(PERIODS), default="validation",
                        help="The final historical test requires explicitly selecting test")
    parser.add_argument("--json", action="store_true", help="Output full metrics and monthly returns")
    args = parser.parse_args()
    try:
        bars, rates = load_history(args.data_dir, args.download, PERIODS[args.through][1])
        report = study(bars, rates, args.through)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    report["source"] = SOURCE
    report["sha256"] = DIGESTS
    report["bars"] = len(bars)
    report["funding_events"] = len(bars)//8
    report["zero_volume_hours"] = sum(c.volume == 0 for c in bars)
    report["windows_utc_ms_exclusive_end"] = {k: PERIODS[k] for k in report["periods"]}
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
        return
    print("BTCUSDT perpetual 1h | historical simulation | 1000 USDT | 10% unleveraged")
    for period, rows in report["periods"].items():
        print(f"\n{period:<22}trades   net USDT   return     max DD   2x costs  +1h delay")
        for k, v in sorted(rows.items(), key=lambda kv: -kv[1]["return_pct"]):
            print(f"{k:<22}{v['trades']:6d} {v['net_pnl']:10.2f} {v['return_pct']:8.2f}% "
                  f"{v['close_mark_drawdown_pct']:8.2f}% {v['double_cost_return_pct']:8.2f}% "
                  f"{v['extra_hour_delay_return_pct']:8.2f}%")
    if "pretest_choice" in report:
        print("Pre-test choice:", report["pretest_choice"])


if __name__ == "__main__":
    main()
