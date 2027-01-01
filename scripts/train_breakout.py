"""Fit and audit the paper-only breakout decision model, without account credentials."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from math import isclose
from pathlib import Path

from core.breakout_model import (
    MIN_EDGE,
    PROFILES,
    SYMBOLS,
    check_bars,
    fit,
    plan,
    training_rows,
    utc,
)
from core.hourly_study import SLOW
from core.perp_history import DIGESTS, END, HOUR, load_history, midnight
from core.replay import ClosedTrade, _replay_segment
from scripts.crosscheck_btc import month_end
from scripts.forward_btc import load_month
from scripts.paired_study import combined_metrics

TEST = midnight("2025-01-01")
VALIDATION = midnight("2024-01-01")
FINAL = midnight("2026-12-01")


def market_data(folder, symbol, download=False, workers=1):
    """The two fitting markets begin in 2022. LTC only tests transfer."""
    if symbol not in (*SYMBOLS, "LTCUSDT"):
        raise ValueError("Unsupported symbol")
    bars, rates, digests = [], [], {}
    if symbol == "BTCUSDT":
        bars, rates = load_history(folder, download)
        digests.update(DIGESTS)
    first = {"BTCUSDT": END, "ETHUSDT": midnight("2022-01-01"), "LTCUSDT": midnight("2024-12-01")}[
        symbol
    ]
    months = [
        f"{y}-{m:02d}"
        for y in range(2022, 2027)
        for m in range(1, 13)
        if first <= midnight(f"{y}-{m:02d}-01") < FINAL
    ]

    def read(month):
        manifest = {}
        rows = load_month(folder, month, month_end(month), download, manifest, symbol)
        return rows, manifest

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for (more, funding), manifest in pool.map(read, months):
            bars.extend(more)
            rates.extend(funding)
            digests.update(manifest)
    check_bars(bars)
    if len(bars) != len(rates) or bars[-1].timestamp + HOUR != FINAL:
        raise ValueError("Incomplete market data")
    return (bars, rates), digests


def train(dataset, cutoff):
    rows = [r for symbol in SYMBOLS for r in training_rows(symbol, *dataset[symbol], cutoff)]
    model = fit(rows, cutoff)
    return model, {
        "cutoff_exclusive": utc(cutoff),
        "n": len(rows),
        "examples_per_market": dict(Counter(r.market for r in rows)),
        "last_label_end": utc(max(r.label_end_ms for r in rows)),
        "positive_outcomes": {name: sum(r.y[j] > 0 for r in rows) for j, name in enumerate(PROFILES)},
    }


def simulate(bars, rates, model, start, end, baseline=False):
    a = (start - bars[0].timestamp) // HOUR
    b = (end - bars[0].timestamp) // HOUR
    if not 0 < a < b <= len(bars):
        raise ValueError("Missing evaluation window")
    bars, rates = bars[:b], rates[:b]
    decisions, profiles, explanations = plan(bars, model, a, baseline=baseline)

    def run(multiplier=1, delay=0):
        config = replace(
            SLOW, fee_bps=SLOW.fee_bps * multiplier, slippage_bps=SLOW.slippage_bps * multiplier
        )
        signals = ([0] * delay + decisions)[:b]
        exits = {i + delay: profile for i, profile in profiles.items()}
        result = _replay_segment(bars, signals, config, a, b, rates, exit_profiles=exits)
        result["trades"] = [ClosedTrade(**t) for t in result["trades"]]
        if not isclose(
            sum(t.net_pnl for t in result["trades"]), result["metrics"]["net_pnl"], abs_tol=1e-7
        ):
            raise ArithmeticError("Unreconciled trade outcomes")
        return result

    base = run()
    profiles_used = Counter(
        "shorter" if profiles[t.entry_index - 1] == PROFILES["shorter"] else "longer"
        for t in base["trades"]
    )
    checks = [x for i, x in explanations.items() if i < b - 1]
    base["metrics"].update(
        {
            "exit_plans_used": dict(profiles_used),
            "skipped_signals": sum(x["profile"] is None for x in checks),
            "double_cost_return_pct": run(multiplier=2)["metrics"]["return_pct"],
            "extra_hour_delay_return_pct": run(delay=1)["metrics"]["return_pct"],
        }
    )
    return base, bars[a:b]


def evaluate(data, model, start, end, markets=SYMBOLS):
    summary = {}
    for name in ("trained_filter", "original_breakout"):
        accounts, hours = {}, None
        for symbol in markets:
            account, bars = simulate(
                *data[symbol], model, start, end, baseline=name == "original_breakout"
            )
            if hours and [c.timestamp for c in hours] != [c.timestamp for c in bars]:
                raise ValueError("Different timestamps across markets")
            accounts[symbol] = account
            hours = bars
        per_market = {s: r["metrics"] for s, r in accounts.items()}
        if len(markets) == 2:
            pair = combined_metrics(hours, *accounts.values())
            for key in ("double_cost_return_pct", "extra_hour_delay_return_pct"):
                pair[key] = sum(m[key] for m in per_market.values()) * 0.5
            per_market["paired"] = pair
        summary[name] = per_market
    return summary


def experiment(data, manifests):
    # Each fit uses only fully resolved labels from earlier data. There is no
    # search for hyperparameters on the evaluated periods.
    early, development = train(data, VALIDATION)
    validation = evaluate(data, early, VALIDATION, TEST)
    frozen, fit_info = train(data, TEST)
    temporal = evaluate(data, frozen, TEST, FINAL)
    transfer = evaluate(data, frozen, TEST, FINAL, ("LTCUSDT",))
    recent, refit_info = train(data, FINAL)
    scores, reference = (temporal[k]["paired"] for k in ("trained_filter", "original_breakout"))
    screens = {
        "at_least_30_test_trades": scores["trades"] >= 30,
        "positive_after_doubled_costs": scores["double_cost_return_pct"] > 0,
        "higher_return_than_breakout": scores["return_pct"] > reference["return_pct"],
        "no_larger_drawdown": scores["close_mark_drawdown_pct"] <= reference["close_mark_drawdown_pct"],
        "positive_validation": validation["trained_filter"]["paired"]["return_pct"] > 0,
        "positive_transfer": transfer["trained_filter"]["LTCUSDT"]["return_pct"] > 0,
    }
    report = {
        "scope": "Hourly historical simulation only. Previously inspected BTC/ETH periods. LTC transfer is exploratory.",
        "edge_hurdle_pct": MIN_EDGE,
        "exit_profiles": {k: asdict(v) for k, v in PROFILES.items()},
        "market_hours": {k: len(v[0]) for k, v in data.items()},
        "input_sha256": manifests,
        "development_fit": development,
        "validation_2024": validation,
        "frozen_fit": fit_info,
        "frozen_model": asdict(frozen),
        "test_2025_01_to_2026_11": temporal,
        "ltc_transfer": transfer,
        "checks": screens,
        "all_checks_passed": all(screens.values()),
        "shadow_refit": refit_info,
        "execution": "shadow only",
    }
    return report, recent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path(".research-data"))
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    parser.add_argument(
        "--output", type=Path, required=True, help="New directory for model and evaluation"
    )
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new directory. Existing model files will not be overwritten.")
    data, manifests = {}, {}
    for symbol in (*SYMBOLS, "LTCUSDT"):
        data[symbol], manifest = market_data(args.data_dir, symbol, args.download, args.workers)
        manifests.update(manifest)
    report, model = experiment(data, manifests)
    outputs = {
        k: json.dumps(v, indent=2, allow_nan=False) + "\n"
        for k, v in (("breakout.json", asdict(model)), ("evaluation.json", report))
    }
    args.output.mkdir(parents=True, exist_ok=False)
    for name, content in outputs.items():
        (args.output / name).write_text(content, encoding="utf-8")
    print("Shadow refit", report["shadow_refit"])
    print("Screen", report["checks"])
    for section, market in (
        ("validation_2024", "paired"),
        ("test_2025_01_to_2026_11", "paired"),
        ("ltc_transfer", "LTCUSDT"),
    ):
        for rule, rows in report[section].items():
            m = rows[market]
            print(
                section,
                rule,
                m["trades"],
                "trades | return {:.3f}% | DD {:.3f}% | 2x costs {:.3f}%".format(
                    m["return_pct"], m["close_mark_drawdown_pct"], m["double_cost_return_pct"]
                ),
            )


if __name__ == "__main__":
    main()
