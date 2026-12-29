"""CLI for offline, chronological research comparison. Never places orders."""
import argparse
import json
import math
from dataclasses import asdict, replace
from pathlib import Path

from core.replay import (
    ReplaySettings, read_candles, stress_fixed_selection, synthetic_candles,
    validate_candles, walk_forward,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--csv", type=Path, help="Local complete, regularly spaced OHLCV candles")
    source.add_argument("--synthetic", action="store_true", help="Fabricated data for smoke tests only")
    parser.add_argument("--synthetic-bars", type=int, default=2400)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--train-bars", type=int, default=900)
    parser.add_argument("--test-bars", type=int, default=300)
    parser.add_argument("--min-training-trades", type=int, default=5)
    parser.add_argument("--starting-balance", type=float, default=1000)
    parser.add_argument("--allocation", type=float, default=.10)
    parser.add_argument("--stop-pct", type=float, default=.01, help="Decimal fraction")
    parser.add_argument("--target-pct", type=float, default=.02, help="Decimal fraction")
    parser.add_argument("--fee-bps", type=float, default=5)
    parser.add_argument("--slippage-bps", type=float, default=2)
    parser.add_argument("--funding-stress-bps-per-bar", type=float, default=0)
    parser.add_argument("--max-bars", type=int, default=24)
    parser.add_argument("--stress-multiplier", type=float, default=2, help="Multiply fee and slippage costs on fixed test selections")
    parser.add_argument("--include-trades", action="store_true", help="Include simulated trade rows; omitted by default")
    args = parser.parse_args()
    try:
        if not math.isfinite(args.stress_multiplier) or args.stress_multiplier < 1:
            raise ValueError("Stress multiplier must be finite and at least one")
        candles = synthetic_candles(args.synthetic_bars, args.seed) if args.synthetic else read_candles(args.csv)
        settings = ReplaySettings(
            initial_balance=args.starting_balance, allocation=args.allocation,
            stop_pct=args.stop_pct, target_pct=args.target_pct, fee_bps=args.fee_bps,
            slippage_bps=args.slippage_bps, funding_stress_bps_per_bar=args.funding_stress_bps_per_bar,
            max_bars=args.max_bars)
        result = walk_forward(candles, settings, args.train_bars, args.test_bars, args.min_training_trades)
        stressed = replace(settings, fee_bps=settings.fee_bps * args.stress_multiplier,
                           slippage_bps=settings.slippage_bps * args.stress_multiplier)
        stress = stress_fixed_selection(candles, stressed, result["folds"])
    except (ValueError, OSError, OverflowError) as exc:
        parser.error(str(exc))
    report = {
        "data": "FABRICATED SYNTHETIC — not market evidence" if args.synthetic else "USER-SUPPLIED CSV — not independently verified",
        "symbol": "unspecified single series",
        "bars": len(candles),
        "interval_ms": validate_candles(candles),
        "first_open_ms": candles[0].timestamp,
        "last_open_ms": candles[-1].timestamp,
        "settings": asdict(settings),
        "method": "Rolling in-sample selection; contiguous non-overlapping test windows; no retuning under cost stress; each fold flat at start/end.",
        "limitations": "One unleveraged position; modeled costs and candle fills only; no funding history, order book, spread, liquidation, latency, live execution or guarantee. Drawdown is close-mark sampled, not intrabar.",
        "baseline_test": result["baseline"],
        "selected_test": result["selected"],
        "cost_stress_multiplier": args.stress_multiplier,
        "fixed_selection_stress_test": stress,
        "ignored_trailing_bars": result["ignored_trailing_bars"],
        "folds": [],
    }
    for fold in result["folds"]:
        row = {k: v for k, v in fold.items() if k not in ("baseline", "selected")}
        for key in ("baseline", "selected"):
            row[key] = fold[key]["metrics"]
            if args.include_trades:
                row[key + "_simulated_trades"] = fold[key]["trades"]
        report["folds"].append(row)
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
