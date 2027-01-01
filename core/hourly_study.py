"""Hourly BTCUSDT study. Entry indicators use completed prices only."""
from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime, timezone
import math
from random import Random

from core.perp_history import HOUR, START, END, midnight
from core.replay import (BASELINE, CANDIDATES, ReplaySettings, close_decisions, ema,
                         ClosedTrade, _metrics, _replay_segment, validate_candles)

# January 2022 supplies warm-up. Endpoints are exclusive.
PERIODS = {
    "development": (midnight("2022-02-01"), midnight("2024-01-01")),
    "validation": (midnight("2024-01-01"), midnight("2025-01-01")),
    "test": (midnight("2025-01-01"), END),
}
REFERENCES = ("cash", "passive_long")
BASE = ReplaySettings()
SWING = replace(BASE, stop_pct=.03, target_pct=.09, max_bars=7*24)
SLOW = replace(BASE, stop_pct=.04, target_pct=.12, max_bars=14*24)


def _rsi(closes, period=14):
    """One-pass Wilder RSI. Missing values during initialization."""
    up = down = 0.0
    values = [None] * len(closes)
    for i in range(1, len(closes)):
        change = closes[i] - closes[i-1]
        if i <= period:
            up += max(0, change) / period
            down += max(0, -change) / period
        else:
            up = (up * (period-1) + max(0, change)) / period
            down = (down * (period-1) + max(0, -change)) / period
        if i >= period:
            values[i] = 100 * up / (up + down) if up + down else 50.0
    return values


def _events(stream, cooldown):
    """Keep the first nonzero transition after a minimum signal spacing."""
    last = -cooldown
    result = [0] * len(stream)
    for i, side in enumerate(stream):
        if side and (i == 0 or stream[i-1] != side) and i-last >= cooldown:
            result[i] = side
            last = i
    return result


def rules(bars):
    """Original replay rules and research alternatives fixed before final testing."""
    if validate_candles(bars) != HOUR:
        raise ValueError("Strategies require hourly data")
    strategies = {s.name: (close_decisions(bars, s), BASE) for s in (BASELINE, *CANDIDATES)}
    # Reduce repeated re-entry in the same trend, and separately test slower exits.
    first = _events(strategies["ema_macd_mtf4"][0], 24)
    strategies["mtf_first"] = first, BASE
    strategies["mtf_swing"] = first, SWING
    closes = [b.close for b in bars]
    highs = [b.high for b in bars]
    lows = [b.low for b in bars]
    slow = ema(closes, 28*24)
    fast = ema(closes, 7*24)
    rsi = _rsi(closes)
    breakout, pullback, reversion, trend = ([0]*len(bars) for _ in range(4))
    for i in range(48, len(bars)):
        # A close outside the preceding 20 days' high/low range.
        if i >= 480:
            breakout[i] = int(closes[i] > max(highs[i-480:i])) - int(closes[i] < min(lows[i-480:i]))
        # First RSI recovery after an extreme. Trend pullbacks have a separate threshold.
        if rsi[i-1] <= 25 < rsi[i]:
            reversion[i] = 1
        elif rsi[i-1] >= 75 > rsi[i]:
            reversion[i] = -1
        if i >= 28*24:
            trend[i] = (fast[i] > slow[i]) - (fast[i] < slow[i])
            if trend[i] > 0 and rsi[i-1] <= 35 < rsi[i]:
                pullback[i] = 1
            elif trend[i] < 0 and rsi[i-1] >= 65 > rsi[i]:
                pullback[i] = -1
    strategies["breakout_20d"] = _events(breakout, 24), SLOW
    strategies["trend_pullback"] = _events(pullback, 24), SWING
    strategies["rsi_recovery"] = _events(reversion, 24), BASE
    strategies["trend_7d_28d"] = _events(trend, 24), SLOW
    # Development iteration: require alignment with the slower trend, or
    # check that trend weekly to allow re-entry after an early exit.
    aligned = [side if side == trend[i] else 0 for i, side in enumerate(first)]
    strategies["aligned_swing"] = aligned, SWING
    weekly = [side if (bar.timestamp + HOUR) % (7*24*HOUR) == 4*24*HOUR else 0
              for bar, side in zip(bars, trend)]  # Monday 00:00 UTC
    strategies["weekly_trend"] = weekly, SLOW
    strategies["passive_long"] = [1]*len(bars), replace(BASE, use_barriers=False, max_bars=10**9)
    strategies["cash"] = [0]*len(bars), BASE
    return strategies


def monthly_returns(bars, curve, initial):
    """Net monthly percentage returns from one continuous equity curve."""
    if len(bars) != len(curve):
        raise ValueError("Missing hourly marks")
    ending = {}
    for bar, mark in zip(bars, curve):
        key = datetime.fromtimestamp(bar.timestamp/1000, timezone.utc).strftime("%Y-%m")
        ending[key] = mark
    result = {}
    for month, value in ending.items():
        result[month] = 100 * (value / initial - 1)
        initial = value
    return result


def block_range(monthly, draws=2000):
    """Descriptive 5th/95th return percentiles from circular 3-month blocks."""
    rng = Random(142)
    values = list(monthly.values())
    n = len(values)
    simulations = []
    for _ in range(draws):
        sample = []
        while len(sample) < n:
            start = rng.randrange(n)
            sample.extend(values[(start+j) % n] for j in range(3))
        simulations.append(100 * (math.prod(1 + r/100 for r in sample[:n]) - 1))
    simulations.sort()
    return [simulations[int(draws*.05)], simulations[int(draws*.95)]]


def _costs(settings, multiplier):
    return replace(settings, fee_bps=multiplier * settings.fee_bps,
                   slippage_bps=multiplier * settings.slippage_bps)


def rolling_plan(bars, rates, entries, start, end, robust):
    """Select only from completed prior windows. Close at each fold end.

    The original selector uses a 900-hour training window and 300-hour
    test blocks. The challenger uses 180 days at doubled trading costs
    and a 30-day step. Both may decline a trade. Keep the final short fold.
    """
    if robust:
        lookback, step = 180*24, 30*24
        pool = [name for name in entries if name not in REFERENCES]
    else:
        lookback, step = 900, 300
        pool = [s.name for s in CANDIDATES]
    plan = []
    first = max(start, lookback)
    if first > start:
        plan.append((start, min(first, end), "cash"))
    for i in range(first, end, step):
        eligible = []
        for name in pool:
            signals, settings = entries[name]
            train = _replay_segment(bars, signals, _costs(settings, 2 if robust else 1),
                                    i-lookback, i, rates)["metrics"]
            score = train["return_pct"] - train["close_mark_drawdown_pct"]
            if train["trades"] >= 5 and score > 0:
                eligible.append((score, name))
        selected = max(eligible, default=(0, "cash"))[1]
        plan.append((i, min(i+step, end), selected))
    return plan


def run_plan(bars, rates, entries, plan, multiplier=1, lag=False):
    """Chain flat-start segments with compounding and frozen strategy choices."""
    start = plan[0][0]
    balance = BASE.initial_balance
    curve, trades = [], []
    exposed = 0
    for a, b, name in plan:
        if not (a == start + len(curve) and 0 < a < b <= len(bars)):
            raise ValueError("Discontinuous or invalid fold")
        signals, settings = entries[name]
        params = replace(_costs(settings, multiplier), initial_balance=balance)
        if lag:
            # Don't enter on a signal from before this plan was selected.
            signals = [0] + signals[:-1]
            signals[a-1] = 0
        result = _replay_segment(bars, signals, params, a, b, rates)
        curve.extend(result["equity_curve"])
        trades.extend(ClosedTrade(**t) for t in result["trades"])
        balance = curve[-1]
        exposed += round(result["metrics"]["exposure_pct"] * (b-a)/100)
    return {"metrics": _metrics(trades, curve, BASE.initial_balance, exposed, len(curve)),
            "trades": trades, "equity_curve": curve}


def evaluate(bars, rates, entries, plan):
    base = run_plan(bars, rates, entries, plan)
    high = run_plan(bars, rates, entries, plan, multiplier=2)
    late = run_plan(bars, rates, entries, plan, lag=True)
    start, end = plan[0][0], plan[-1][1]
    monthly = monthly_returns(bars[start:end], base["equity_curve"], BASE.initial_balance)
    m = base["metrics"]
    pnl = sum(t.net_pnl for t in base["trades"])
    if not math.isclose(pnl, m["net_pnl"], abs_tol=1e-7):
        raise ArithmeticError("Trade journal and equity disagree")
    return {
        **m, "double_cost_return_pct": high["metrics"]["return_pct"],
        "extra_hour_delay_return_pct": late["metrics"]["return_pct"],
        "positive_months": sum(v > 0 for v in monthly.values()),
        "monthly_pct": monthly, "resampled_5th_95th_pct": block_range(monthly),
    }


def select(development, validation):
    """Only pre-test data may nominate a strategy for further paper research."""
    eligible = []
    for name, dev in development.items():
        if name in REFERENCES:
            continue
        val = validation[name]
        if (dev["trades"] >= 20 and val["trades"] >= 10
                and min(dev["return_pct"], val["return_pct"],
                        dev["double_cost_return_pct"], val["double_cost_return_pct"]) > 0):
            eligible.append(name)
    return max(eligible, key=lambda name: (validation[name]["return_pct"], name), default="cash")


def study(bars, rates, through="validation"):
    if (bars[0].timestamp != START or bars[-1].timestamp + HOUR != PERIODS[through][1]
            or len(bars) != len(rates)):
        raise ValueError("Supply exactly the specified study period")
    if not all(math.isfinite(rate) for rate in rates):
        raise ValueError("Non-finite funding rate")
    entries = rules(bars)
    report = {"periods": {}, "settings": {k: asdict(v[1]) for k, v in entries.items()},
              "rolling_plans": {}}
    for part, (start, end) in PERIODS.items():
        a, b = (start-START)//HOUR, (end-START)//HOUR
        section = {name: evaluate(bars, rates, entries, [(a, b, name)]) for name in entries}
        report["rolling_plans"][part] = {}
        for name, robust in (("rolling_original", False), ("rolling_cautious", True)):
            plan = rolling_plan(bars, rates, entries, a, b, robust)
            report["rolling_plans"][part][name] = plan
            section[name] = evaluate(bars, rates, entries, plan)
        report["periods"][part] = section
        if part == "validation":
            report["pretest_choice"] = select(report["periods"]["development"], section)
        if part == through:
            break
    return report
