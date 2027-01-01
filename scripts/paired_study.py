"""Exploratory synchronized two-market comparison of the frozen strategy list."""
import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
from math import isclose
from pathlib import Path

from core.hourly_study import BASE, block_range, monthly_returns, rules, run_plan, rolling_plan
from core.perp_history import HOUR, load_history, midnight
from scripts.crosscheck_btc import month_end
from scripts.audit_btc import recompute
from scripts.forward_btc import load_month

INITIAL = BASE.initial_balance
FIRST = midnight("2025-01-01")
LAST = midnight("2026-12-01")


def _load(folder, symbol):
    if symbol == "BTCUSDT":
        bars, rates = load_history(folder)
    else:
        bars, rates = [], []
    start = "2026-05" if bars else "2024-10"
    for year in (2024, 2025, 2026):
        for m in range(1,13):
            month = f"{year}-{m:02d}"
            if start <= month <= "2026-11":
                extra, funding = load_month(folder, month, month_end(month), False, {}, symbol)
                bars.extend(extra)
                rates.extend(funding)
    first = (FIRST-bars[0].timestamp)//HOUR
    if bars[first].timestamp != FIRST or bars[-1].timestamp+HOUR != LAST:
        raise ValueError("Wrong window for portfolio analysis")
    entries = rules(bars)
    plans = {k:[(first, len(bars), k)] for k in entries}
    for name, robust in (("rolling_original", False), ("rolling_cautious", True)):
        plans[name] = rolling_plan(bars, rates, entries, first, len(bars), robust)
    return bars, rates, entries, first, plans


def combine(btc, eth, field="equity_curve"):
    # Each path starts at 1000 and sizing is proportional to equity. Scaling
    # to half capital exactly reproduces two independent 500-USDT accounts.
    if len(btc[field]) != len(eth[field]) or not btc[field]:
        raise ValueError("Both markets need a mark for every hour")
    return [(x+y)*.5 for x,y in zip(btc[field], eth[field])]


def combined_metrics(bars, btc, eth):
    curve = combine(btc, eth)
    peak, drawdown = INITIAL, 0
    for equity in curve:
        peak = max(peak, equity)
        drawdown = max(drawdown, 100*(peak-equity)/peak)
    monthly = monthly_returns(bars, curve, INITIAL)
    trade_pnls = [t.net_pnl*.5 for account in (btc,eth) for t in account["trades"]]
    if not isclose(sum(trade_pnls), curve[-1]-INITIAL, abs_tol=1e-7):
        raise ArithmeticError("Portfolio fills do not reconcile")
    return {
        "trades":len(trade_pnls), "wins":sum(p>0 for p in trade_pnls),
        "ending_usdt":curve[-1], "net_usdt":curve[-1]-INITIAL,
        "return_pct":100*(curve[-1]/INITIAL-1), "close_mark_drawdown_pct":drawdown,
        "fees":sum(t.fees*.5 for account in (btc,eth) for t in account["trades"]),
        "funding_paid":sum(t.funding_paid*.5 for account in (btc,eth) for t in account["trades"]),
        "slippage_estimate":sum(t.slippage_estimate*.5 for account in (btc,eth) for t in account["trades"]),
        "sum_excluding_best_two":sum(sorted(trade_pnls, reverse=True)[2:]),
        "positive_months":sum(v>0 for v in monthly.values()),
        "resampled_5th_95th_pct":block_range(monthly), "monthly_pct":monthly,
    }


def paired(folder):
    markets = {symbol:_load(folder, symbol) for symbol in ("BTCUSDT","ETHUSDT")}
    bars = markets["BTCUSDT"][0][markets["BTCUSDT"][3]:]
    times = [b.timestamp for b in bars]
    if any(times != [b.timestamp for b in series[first:]] for series,_,_,first,_ in markets.values()):
        raise ValueError("Market timestamps do not align")
    def run(name, **kwargs):
        return [run_plan(series, rates, entries, plans[name], **kwargs)
                for series,rates,entries,_,plans in markets.values()]
    ranking = {}
    for name in markets["BTCUSDT"][4]:
        base = run(name)
        stats = combined_metrics(bars, *base)
        for label, options in (("double_cost_return_pct", dict(multiplier=2)),
                               ("extra_hour_delay_return_pct", dict(lag=True))):
            stats[label] = 100*(combine(*run(name, **options))[-1]/INITIAL-1)
        ranking[name] = stats
    ranking = dict(sorted(ranking.items(), key=lambda pair:-pair[1]["net_usdt"]))
    leader = next(iter(ranking))
    ledger = []
    for symbol, account in zip(markets, run(leader)):
        series, rates, _, first, _ = markets[symbol]
        if leader == "breakout_20d":
            ending, check = recompute(series, rates, first, breakout=True)
            if (not isclose(ending, account["metrics"]["ending_balance"], abs_tol=1e-7, rel_tol=0)
                    or len(check) != len(account["trades"])):
                raise ArithmeticError("Independent breakout account disagrees")
            for trade, expected in zip(account["trades"], check):
                if any(not isclose(getattr(trade, key), value, abs_tol=1e-7, rel_tol=0)
                       for key, value in expected.items()):
                    raise ArithmeticError("Independent breakout trade disagrees")
        for trade in account["trades"]:
            row = asdict(trade)
            row["market"] = symbol
            for event in ("entry", "exit"):
                ts = series[row.pop(event+"_index")].timestamp
                row[event+"_hour_utc"] = datetime.fromtimestamp(ts/1000,timezone.utc).isoformat()
            for key in ("gross_pnl","fees","slippage_estimate","funding_stress","funding_paid","net_pnl"):
                row[key] *= .5
            ledger.append(row)
    return {"scope":"Exploratory after examining both markets. Historical simulations only.",
            "window":"2025-01-01 through 2026-11-30 UTC", "hourly_marks":len(bars),
            "initial_usdt":INITIAL, "market_weights":{"BTCUSDT":.5, "ETHUSDT":.5},
            "rebalancing":False, "ranking":ranking, "highest_historical_net":leader,
            "leader_trades":sorted(ledger, key=lambda r:r["exit_hour_utc"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path(".research-data"))
    args = parser.parse_args()
    print(json.dumps(paired(args.data_dir), indent=2, allow_nan=False))
