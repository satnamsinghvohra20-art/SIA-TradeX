"""Independently reconstruct the frozen 7/28-day rule and audit each test fill.

No orders. This second implementation uses decimal arithmetic and derives
entries from completed bars directly. It also checks parameter sensitivity
after the test, without choosing new settings.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal as D, localcontext
import json
from math import isclose
from pathlib import Path

from core.hourly_study import PERIODS, SLOW, _events, rules
from core.perp_history import HOUR, START, load_history
from core.replay import ema, replay


def _time(t):
    return datetime.fromtimestamp(t/1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


def recompute(bars, rates, first, *, breakout=False, trend_filter=False):
    """Rebuild the fixed study independently of the general simulation helpers."""
    with localcontext() as context:
        context.prec = 36
        balance = D("1000")
        slippage, fee = D(".0002"), D(".0005")
        fast = slow = D(str(bars[0].close))
        previous = pending = 0
        last_signal = -24
        active = False
        trades = []
        for i, bar in enumerate(bars):
            o, h, l, c = (D(str(v)) for v in (bar.open, bar.high, bar.low, bar.close))
            if active:
                funding += side * qty * o * D(str(rates[i]))
            elif i >= first and pending and bars[i-1].volume > 0 and bar.volume > 0:
                side, entered = pending, i
                entry = o * (1 + side*slippage)
                qty = balance / (10 * entry * (1+fee))
                stop, target = entry * (1-side*D(".04")), entry * (1+side*D(".12"))
                active = True
                funding = D("0")
            if active and bar.volume > 0:
                adverse, favorable = (l,h) if side > 0 else (h,l)
                exit_at = None
                if side*(o-stop) <= 0:
                    exit_at = o
                elif side*(o-target) >= 0:
                    exit_at = target
                elif side*(adverse-stop) <= 0:
                    exit_at = stop
                elif side*(favorable-target) >= 0:
                    exit_at = target
                elif i-entered >= 335 or i == len(bars)-1:
                    exit_at = c
                if exit_at is not None:
                    price = exit_at * (1-side*slippage)
                    fees = qty * (entry+price) * fee
                    pnl = side*qty*(price-entry) - fees - funding
                    balance += pnl
                    trades.append(dict(entry_index=entered, exit_index=i, side=side,
                                       entry_price=float(entry), exit_price=float(price),
                                       net_pnl=float(pnl), fees=float(fees), funding_paid=float(funding)))
                    active = False
            fast = (167*fast + 2*c)/169
            slow = (671*slow + 2*c)/673
            direction = (fast > slow) - (fast < slow) if i >= 672 else 0
            if breakout:
                direction = 0
                if i >= 480:
                    prior = bars[i-480:i]
                    if bar.close > max(item.high for item in prior):
                        direction = 1
                    elif bar.close < min(item.low for item in prior):
                        direction = -1
            pending = 0
            if direction != previous and direction and i-last_signal >= 24:
                pending, last_signal = direction, i
                if trend_filter and direction != (fast > slow) - (fast < slow):
                    pending = 0
            previous = direction
        if active:
            raise ValueError("Cannot end audit with an unpriced position")
        return float(balance), trades


def audit(bars, rates, first):
    if not 0 < first < len(bars) or len(rates) != len(bars):
        raise ValueError("Missing history or invalid test start")
    ending, independent = recompute(bars, rates, first)
    decisions, config = rules(bars)["trend_7d_28d"]
    result = replay(bars, decisions, config, first, funding_rates=rates)
    if (not isclose(result["metrics"]["ending_balance"], ending, rel_tol=0, abs_tol=1e-7)
            or len(result["trades"]) != len(independent)):
        raise ArithmeticError("Independent audit disagrees with historical replay")
    for a,b in zip(result["trades"], independent):
        if any(not isclose(a[k], value, rel_tol=0, abs_tol=1e-7) for k,value in b.items()):
            raise ArithmeticError("Entry, exit or cash flow differs")
        b.update(entry_hour_utc=_time(bars[b["entry_index"]].timestamp),
                 exit_hour_utc=_time(bars[b["exit_index"]].timestamp), exit_reason=a["exit_reason"])
    pnls = sorted([t["net_pnl"] for t in independent], reverse=True)
    sensitivity = {}
    closes = [b.close for b in bars]
    # Four local perturbations, for fragility checks only. No re-optimization.
    for fast, slow in [(6,28), (8,28), (7,24), (7,32)]:
        spread = [(f>s)-(f<s) if i >= slow*24 else 0 for i,(f,s) in
                  enumerate(zip(ema(closes, fast*24), ema(closes, slow*24)))]
        m = replay(bars, _events(spread, 24), SLOW, first, funding_rates=rates)["metrics"]
        sensitivity[f"{fast}d_{slow}d"] = {k:m[k] for k in ("trades", "return_pct","close_mark_drawdown_pct")}
    return dict(ending_balance=ending, largest_net_trade=max(pnls, default=None),
                sum_excluding_best=sum(pnls[1:]), sum_excluding_best_two=sum(pnls[2:]),
                sensitivity=sensitivity, trades=independent)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path(".research-data"))
    args = parser.parse_args()
    bars, rates = load_history(args.data_dir)
    print(json.dumps(audit(bars, rates, (PERIODS["test"][0]-START)//HOUR), indent=2, allow_nan=False))
