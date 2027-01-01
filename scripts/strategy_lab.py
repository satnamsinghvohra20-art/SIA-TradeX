"""Compare fixed rules and expanding quarterly fits on public hourly data."""

import argparse
import json
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

from core.breakout_model import (
    HOUR,
    PROFILES,
    SYMBOLS,
    breakout_events,
    check_bars,
    features,
    fit,
    training_rows,
    utc,
)
from core.hourly_study import SLOW, SWING, _events, monthly_returns, rules
from core.perp_history import midnight
from core.replay import _replay_segment, ema
from scripts.audit_btc import recompute
from scripts.forward_breakout import api_month, month_end
from scripts.forward_btc import load_month
from scripts.train_breakout import TEST, market_data

MID = midnight("2026-01-01")
END = midnight("2027-01-01")
TRANSFER = "SOLUSDT"


def history(folder, symbol, download):
    if symbol in SYMBOLS:
        (bars, rates), manifest = market_data(folder, symbol, download, workers=3)
    elif symbol == TRANSFER:
        bars, rates, manifest = [], [], {}
        for y in range(2024, 2027):
            for m in range(1, 13):
                month = f"{y}-{m:02d}"
                if "2024-10" <= month < "2026-12":
                    b, r = load_month(folder, month, month_end(month), download, manifest, symbol)
                    bars.extend(b)
                    rates.extend(r)
    else:
        raise ValueError("Unknown market")
    b, r = api_month(folder, symbol, "2026-12", END, download, manifest)
    bars.extend(b)
    rates.extend(r)
    check_bars(bars)
    if bars[-1].timestamp + HOUR != END or len(rates) != len(bars):
        raise ValueError("Incomplete series")
    return (bars, rates), manifest


def quarterly(data):
    # Labels are generated once, then excluded until their full horizon has elapsed.
    rows = [r for s in SYMBOLS for r in training_rows(s, *data[s], END)]
    models = []
    for year in [2025, 2026]:
        for month in (1, 4, 7, 10):
            cutoff = midnight(f"{year}-{month:02d}-01")
            models.append(fit([r for r in rows if r.label_end_ms < cutoff], cutoff))
    return models, fit(rows, END)


def learned(bars, models):
    signals = [0] * len(bars)
    profiles = {}
    for i, side in enumerate(breakout_events(bars)):
        fill = bars[i].timestamp + HOUR
        if not side or not bars[i].volume or fill < models[0].cutoff_ms:
            continue
        current = next(m for m in reversed(models) if m.cutoff_ms <= fill)
        chosen = current.score(features(bars, i, side))["profile"]
        if chosen:
            signals[i] = side
            profiles[i] = PROFILES[chosen]
    return signals, SLOW, profiles


def candidates(bars, models):
    result = {name: (signal, config, None) for name, (signal, config) in rules(bars).items()}
    result["frozen_model"] = learned(bars, models[:1])
    result["quarterly_model"] = learned(bars, models)
    close = np.array([c.close for c in bars])
    high = np.array([c.high for c in bars])
    low = np.array([c.low for c in bars])
    volume = np.array([c.volume for c in bars])
    window = np.lib.stride_tricks.sliding_window_view
    liquid = np.r_[np.zeros(168, dtype=bool), volume[168:] > window(volume[:-1], 168).mean(axis=1)]
    trend = np.sign(np.array(ema(close.tolist(), 168)) - ema(close.tolist(), 672))
    for days in (5, 10, 20, 40):
        n = days * 24
        above = close[n:] > window(high[:-1], n).max(axis=1)
        below = close[n:] < window(low[:-1], n).min(axis=1)
        raw = np.r_[np.zeros(n, dtype=int), above.astype(int) - below.astype(int)]
        events = np.array(_events(raw.tolist(), 24))
        for tag, mask in (
            ("both", True),
            ("trend", events == trend),
            ("volume", liquid),
            ("long", events > 0),
            ("short", events < 0),
        ):
            for config in (SWING, SLOW):
                if days == 20 and tag == "both" and config == SLOW:
                    continue  # already present as breakout_20d
                name = f"channel_{days}d_{tag}_{config.max_bars // 24}d"
                result[name] = ((events * mask).tolist(), config, None)
    for fast, slow in ((2, 10), (5, 20), (10, 40)):
        side = np.sign(np.array(ema(close.tolist(), fast * 24)) - ema(close.tolist(), slow * 24)).astype(
            int
        )
        side[: slow * 24] = 0
        result[f"ema_{fast}_{slow}d"] = (_events(side.tolist(), 24), SLOW, None)
    return result


def account(series, candidate, start, end, cost=1, lag=0):
    bars, rates = series
    signals, config, profiles = candidate
    a, b = [(t - bars[0].timestamp) // HOUR for t in (start, end)]
    if not 1 <= a < b <= len(bars):
        raise ValueError("Invalid period")
    config = replace(config, fee_bps=config.fee_bps * cost, slippage_bps=config.slippage_bps * cost)
    if lag:
        signals = [0] * lag + signals[:-lag]
        if profiles is not None:
            profiles = {i + lag: p for i, p in profiles.items()}
    return _replay_segment(bars, signals, config, a, b, rates, exit_profiles=profiles)


def compare(data, plans, start, end):
    first = next(iter(data))
    hours = [c for c in data[first][0] if start <= c.timestamp < end]
    results = {}
    for name in plans[first]:

        def run(cost=1, lag=0, name=name):
            return [account(data[s], plans[s][name], start, end, cost, lag) for s in data]

        base = run()
        curve = np.mean([r["equity_curve"] for r in base], axis=0)
        peak = np.maximum.accumulate(np.r_[1000.0, curve])[1:]
        dd = float(np.max(100 * (1 - curve / peak)))
        monthly = monthly_returns(hours, curve.tolist(), 1000.0)
        pnl = [t["net_pnl"] / len(base) for r in base for t in r["trades"]]
        if abs(sum(pnl) - (curve[-1] - 1000)) > 1e-6:
            raise ArithmeticError("Trade reconciliation failed")

        def net(accounts):
            return sum(r["metrics"]["return_pct"] for r in accounts) / len(accounts)

        results[name] = {
            "return_pct": net(base),
            "drawdown_pct": dd,
            "trades": len(pnl),
            "worst_month_pct": min(monthly.values()),
            "negative_months": sum(x < 0 for x in monthly.values()),
            "worst_trade_usdt": min(pnl, default=0),
            "net_without_top_two_usdt": sum(sorted(pnl, reverse=True)[2:]),
            "double_cost_pct": net(run(cost=2)),
            "hour_delay_pct": net(run(lag=1)),
            "market_returns": {s: r["metrics"]["return_pct"] for s, r in zip(data, base)},
        }
    return results


def rank(results):
    eligible = [
        k
        for k, r in results.items()
        if r["trades"] >= 30
        and r["drawdown_pct"] > 0
        and min(
            r["double_cost_pct"],
            r["hour_delay_pct"],
            r["net_without_top_two_usdt"],
            *r["market_returns"].values(),
        )
        > 0
    ]
    return {
        "highest_return": max(results, key=lambda k: results[k]["return_pct"]),
        "balanced": max(
            eligible, key=lambda k: results[k]["return_pct"] / results[k]["drawdown_pct"], default=None
        ),
        "eligible": len(eligible),
    }


def audit_trend(series, plan):
    """Reconcile the fixed 20-day trend candidate to an independent decimal replay."""
    bars, rates = series
    first = (TEST - bars[0].timestamp) // HOUR
    ending, ledger = recompute(bars, rates, first, breakout=True, trend_filter=True)
    actual = account(series, plan, TEST, END)
    if abs(ending - actual["metrics"]["ending_balance"]) > 1e-7 or len(ledger) != len(actual["trades"]):
        raise ArithmeticError("Independent balance or count disagrees")
    for expected, trade in zip(ledger, actual["trades"]):
        if any(abs(trade[k] - v) > 1e-7 for k, v in expected.items()):
            raise ArithmeticError("Independent trade disagrees")
    return len(ledger)


def study(folder, download=False):
    data, manifest = {}, {}
    for symbol in SYMBOLS:
        data[symbol], hashes = history(folder, symbol, download)
        manifest.update(hashes)
    models, latest = quarterly(data)
    plans = {s: candidates(data[s][0], models) for s in data}
    selection = compare(data, plans, TEST, MID)
    choice = rank(selection)
    later = compare(data, plans, MID, END)
    combined = compare(data, plans, TEST, END)
    leaders = rank(combined)
    # Hold the signals and exit rules fixed when comparing a smaller allocation.
    smaller = {}
    for s in data:
        smaller[s] = {
            name: (signals, replace(cfg, allocation=0.05), profiles)
            for name, (signals, cfg, profiles) in plans[s].items()
            if name
            in {
                leaders["balanced"],
                leaders["highest_return"],
                choice["balanced"],
                "breakout_20d",
                "quarterly_model",
            }
        }
    reduced = compare(data, smaller, TEST, END)
    # Transfer data cannot affect either selection or training.
    sol, hashes = history(folder, TRANSFER, download)
    manifest.update(hashes)
    sol_plans = candidates(sol[0], models)
    transfer = compare({TRANSFER: sol}, {TRANSFER: sol_plans}, TEST, END)
    audit_name = "channel_20d_trend_14d"
    audited = {s: audit_trend(data[s], plans[s][audit_name]) for s in data}
    audited[TRANSFER] = audit_trend(sol, sol_plans[audit_name])
    return {
        "audited_trades": audited,
        "selection_2025": choice,
        "retrospective": leaders,
        "fit_examples": {utc(m.cutoff_ms): m.n for m in models},
        "research_refit": asdict(latest),
        "year_2025": selection,
        "year_2026": later,
        "full_period": combined,
        "five_percent_allocation": reduced,
        "sol_transfer": transfer,
        "input_sha256": manifest,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path(".research-data"))
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    print(json.dumps(study(args.data_dir, args.download), indent=2, allow_nan=False))
