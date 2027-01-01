"""Deterministic, offline OHLCV research replay. No broker or network access.

Each candle timestamp denotes its OPEN in Unix milliseconds. A decision based on
a candle's close can only enter at the following candle's open. The simulator
is deliberately a small research proxy, not a replay of the entire live engine.
"""
from __future__ import annotations

import csv
import math
import random
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class Candle:
    timestamp: int
    open: float
    high: float
    low: float
    close: float
    volume: float


def validate_candles(candles: Sequence[Candle]) -> int:
    """Reject corrupt, unordered, duplicate, missing or irregular candle bars."""
    if len(candles) < 2:
        raise ValueError("At least two complete candles are required")
    interval = candles[1].timestamp - candles[0].timestamp
    if interval <= 0:
        raise ValueError("Timestamps must strictly increase")
    previous = None
    for c in candles:
        values = (c.open, c.high, c.low, c.close)
        if not isinstance(c.timestamp, int) or c.timestamp < 0:
            raise ValueError("Timestamp must be non-negative Unix milliseconds")
        if not all(math.isfinite(x) and x > 0 for x in values):
            raise ValueError("OHLC prices must be positive and finite")
        if c.low > min(c.open, c.close) or c.high < max(c.open, c.close):
            raise ValueError("Invalid OHLC geometry")
        if not math.isfinite(c.volume) or c.volume < 0:
            raise ValueError("Volume must be finite and non-negative")
        if previous is not None and c.timestamp - previous != interval:
            raise ValueError("Missing, duplicated or irregular candle timestamp")
        previous = c.timestamp
    return interval


def _timestamp(text: str) -> int:
    if text.isdigit():
        timestamp = int(text)
        if timestamp < 100_000_000_000:
            raise ValueError("Numeric timestamps must be Unix milliseconds, not seconds")
        return timestamp
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("ISO timestamps require an explicit time zone")
    return int(dt.timestamp() * 1000)


def read_candles(path: Path) -> list[Candle]:
    """Read local, user-provided CSV. No request to exchanges or other services."""
    required = {"timestamp", "open", "high", "low", "close", "volume"}
    candles = []
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("CSV requires timestamp, open, high, low, close, volume")
        for line_no, row in enumerate(reader, 2):
            try:
                candles.append(Candle(_timestamp(row["timestamp"].strip()),
                    *(float(row[k]) for k in ("open", "high", "low", "close", "volume"))))
            except (AttributeError, TypeError, ValueError) as exc:
                raise ValueError(f"Invalid candle at CSV line {line_no}: {exc}") from exc
    validate_candles(candles)
    return candles


def ema(values: Sequence[float], span: int) -> list[float]:
    if span < 1:
        raise ValueError("EMA span must be positive")
    if not values:
        return []
    alpha = 2.0 / (span + 1)
    result = [values[0]]
    for value in values[1:]:
        result.append(result[-1] + alpha * (value - result[-1]))
    return result


@dataclass(frozen=True)
class Strategy:
    name: str
    fast: int = 12
    slow: int = 26
    macd_confirm: bool = False
    higher_factor: int = 1

    def __post_init__(self):
        if not 1 <= self.fast < self.slow or self.higher_factor < 1:
            raise ValueError("Require 1 <= fast < slow and higher_factor >= 1")


def close_decisions(candles: Sequence[Candle], strategy: Strategy) -> list[int]:
    """Prefix-causal decision stream: -1 short, 0 no entry, +1 long.

    MTF confirmation uses only completed UTC-aligned higher-timeframe bars.
    An incomplete leading group is discarded. Until the higher timeframe has
    warmed up, no MTF candidate signal is emitted.
    """
    interval = validate_candles(candles)
    closes = [c.close for c in candles]
    fast = ema(closes, strategy.fast)
    slow = ema(closes, strategy.slow)
    macd = [f - s for f, s in zip(ema(closes, 12), ema(closes, 26))]
    macd_signal = ema(macd, 9)
    higher_factor = strategy.higher_factor
    higher_period = interval * higher_factor
    # Alignment matters: only count complete buckets on the calendar grid.
    higher_count = 0
    high_fast = high_slow = None
    higher_trend = 0
    bucket_count = 0
    bucket_id = None
    starts_aligned = False
    result = []
    for i, candle in enumerate(candles):
        if higher_factor > 1:
            bucket = candle.timestamp // higher_period
            if bucket != bucket_id:
                bucket_id = bucket
                bucket_count = 0
                starts_aligned = candle.timestamp % higher_period == 0
            bucket_count += 1
            complete = (
                starts_aligned and bucket_count == higher_factor
                and (candle.timestamp + interval) % higher_period == 0
            )
            if complete:
                higher_count += 1
                high_fast = candle.close if high_fast is None else high_fast + 2 / (strategy.fast + 1) * (candle.close - high_fast)
                high_slow = candle.close if high_slow is None else high_slow + 2 / (strategy.slow + 1) * (candle.close - high_slow)
                if higher_count >= strategy.slow * 3:
                    higher_trend = (high_fast > high_slow) - (high_fast < high_slow)
        warmup = max(strategy.slow * 3, 78 if strategy.macd_confirm else 0)
        side = (fast[i] > slow[i]) - (fast[i] < slow[i]) if i + 1 >= warmup else 0
        if strategy.macd_confirm and side * (macd[i] - macd_signal[i]) <= 0:
            side = 0
        if higher_factor > 1 and side != higher_trend:
            side = 0
        result.append(side)
    return result


@dataclass(frozen=True)
class ReplaySettings:
    initial_balance: float = 1000.0
    allocation: float = 0.1  # Research assumption; no leverage.
    stop_pct: float = 0.01
    target_pct: float = 0.02
    fee_bps: float = 5.0
    slippage_bps: float = 2.0
    funding_stress_bps_per_bar: float = 0.0
    max_bars: int = 24
    use_barriers: bool = True

    def __post_init__(self):
        all_numbers = (self.initial_balance, self.allocation, self.stop_pct, self.target_pct,
                       self.fee_bps, self.slippage_bps, self.funding_stress_bps_per_bar)
        if not all(math.isfinite(x) for x in all_numbers):
            raise ValueError("Replay parameters must be finite")
        if self.initial_balance <= 0 or not 0 < self.allocation <= 1:
            raise ValueError("Invalid balance or allocation")
        if not 0 < self.stop_pct < 1 or not 0 < self.target_pct < 1 or self.max_bars < 1:
            raise ValueError("Invalid exits")
        if not 0 <= self.fee_bps < 10000 or not 0 <= self.slippage_bps < 10000 or self.funding_stress_bps_per_bar < 0:
            raise ValueError("Invalid costs")


@dataclass(frozen=True)
class ClosedTrade:
    entry_index: int
    exit_index: int
    side: int
    entry_price: float
    exit_price: float
    gross_pnl: float
    fees: float
    slippage_estimate: float
    funding_stress: float
    net_pnl: float
    exit_reason: str
    funding_paid: float = 0.0  # signed cost from historical events


@dataclass
class _Position:
    index: int
    side: int
    entry: float
    qty: float
    stop: float
    target: float
    entry_fee: float
    entry_slippage: float
    funding: float = 0.0
    funding_paid: float = 0.0


def _exit_trigger(c: Candle, p: _Position):
    """Gap-aware, pessimistic ambiguous OHLC execution.

    Stop gaps fill at the worse opening price; favorable target gaps get no
    price-improvement assumption. When both barriers are touched intrabar and
    the open does not settle the ordering, the stop wins.
    """
    if p.side == 1:
        if c.open <= p.stop:
            return c.open, "stop_gap"
        if c.open >= p.target:
            return p.target, "target_gap"
        if c.low <= p.stop:
            return p.stop, "stop"
        if c.high >= p.target:
            return p.target, "target"
    else:
        if c.open >= p.stop:
            return c.open, "stop_gap"
        if c.open <= p.target:
            return p.target, "target_gap"
        if c.high >= p.stop:
            return p.stop, "stop"
        if c.low <= p.target:
            return p.target, "target"
    return None


def _metrics(trades, equity_curve, initial_balance, bars_exposed, bars):
    pnls = [t.net_pnl for t in trades]
    gains = sum(p for p in pnls if p > 0)
    losses = -sum(p for p in pnls if p < 0)
    peak, max_dd, max_dd_abs = initial_balance, 0.0, 0.0
    for value in equity_curve:
        peak = max(peak, value)
        max_dd_abs = max(max_dd_abs, peak - value)
        max_dd = max(max_dd, (peak - value) / peak)
    ending = equity_curve[-1] if equity_curve else initial_balance
    return {
        "trades": len(trades),
        "wins": sum(p > 0 for p in pnls),
        "losses": sum(p < 0 for p in pnls),
        "flat": sum(p == 0 for p in pnls),
        "ending_balance": ending,
        "net_pnl": ending - initial_balance,
        "return_pct": 100 * (ending / initial_balance - 1),
        "close_mark_drawdown_pct": 100 * max_dd,
        "close_mark_drawdown_usdt": max_dd_abs,
        "win_rate_pct": 100 * sum(p > 0 for p in pnls) / len(pnls) if pnls else None,
        "profit_factor": gains / losses if losses else None,
        "fees": sum(t.fees for t in trades),
        "slippage_estimate": sum(t.slippage_estimate for t in trades),
        "funding_stress": sum(t.funding_stress for t in trades),
        "funding_paid": sum(t.funding_paid for t in trades),
        "exposure_pct": 100 * bars_exposed / bars if bars else 0.0,
    }


def replay(candles: Sequence[Candle], decisions: Sequence[int], settings: ReplaySettings,
           start: int = 0, end: int | None = None, *,
           funding_rates: Sequence[float] | None = None) -> dict:
    """Simulate a flat-start segment [start, end) with previous-close entries.

    One unleveraged, isolated long/short at a time. Optional signed funding
    rates are aligned to candle opens (zero outside events). Carried positions
    settle before new fills, using that open as a mark-price approximation.
    A separate adverse per-bar stress is optional. End segments on a tradable bar.
    """
    end = len(candles) if end is None else end
    if len(decisions) != len(candles) or not 0 <= start < end <= len(candles):
        raise ValueError("Invalid decision series or segment")
    # Direct library consumers validate before replay; walk-forward does this once.
    validate_candles(candles)
    if any(side not in (-1, 0, 1) for side in decisions):
        raise ValueError("Decisions must be -1, 0, or +1")
    if funding_rates is not None and (len(funding_rates) != len(candles)
                                      or any(not math.isfinite(r) for r in funding_rates)):
        raise ValueError("Expected finite funding rates aligned to every candle")
    return _replay_segment(candles, decisions, settings, start, end, funding_rates)


def _replay_segment(candles, decisions, settings, start, end, funding_rates=None, *,
                    exit_profiles=None, flatten_end=True):
    """Optionally lock exit settings at entry, indexed by the decision bar.

    The caller's global size and cost assumptions always apply. A shadow
    monitor can leave the last position open to inspect its pending exits.
    """
    if flatten_end and candles[end - 1].volume <= 0:
        raise ValueError("Cannot flatten a segment on a zero-volume bar")
    fee = settings.fee_bps / 10000
    slip = settings.slippage_bps / 10000
    stress = settings.funding_stress_bps_per_bar / 10000
    balance = settings.initial_balance
    p = None
    trades = []
    marks = []
    exposed = 0
    for i in range(start, end):
        c = candles[i]
        if p is not None and funding_rates is not None:
            payment = p.side * p.qty * c.open * funding_rates[i]
            p.funding_paid += payment
            balance -= payment
        side = decisions[i - 1] if i and candles[i - 1].volume > 0 else 0
        if p is None and c.volume > 0 and side and balance > 0:
            raw = c.open
            entry = raw * (1 + side * slip)
            # Reserve fee capacity even with a full-allocation simulation.
            notional = balance * settings.allocation / (1 + fee)
            qty = notional / entry
            profile = settings if exit_profiles is None else exit_profiles[i - 1]
            p = _Position(i, side, entry, qty,
                          entry * (1 - side * profile.stop_pct),
                          entry * (1 + side * profile.target_pct),
                          notional * fee, abs(entry - raw) * qty)
            balance -= p.entry_fee
        if p is not None:
            exposed += 1
            cost = p.entry * p.qty * stress
            balance -= cost
            p.funding += cost
            trigger = _exit_trigger(c, p) if profile.use_barriers and c.volume > 0 else None
            if trigger is None and c.volume > 0 and i - p.index + 1 >= profile.max_bars:
                trigger = (c.close, "time")
            if trigger is None and flatten_end and i == end - 1:
                trigger = (c.close, "segment_end")
            if trigger is not None:
                raw_exit, reason = trigger
                exit_price = raw_exit * (1 - p.side * slip)
                gross = p.side * (exit_price - p.entry) * p.qty
                exit_fee = exit_price * p.qty * fee
                net = gross - p.entry_fee - exit_fee - p.funding - p.funding_paid
                balance += gross - exit_fee
                trades.append(ClosedTrade(p.index, i, p.side, p.entry, exit_price, gross,
                    p.entry_fee + exit_fee, p.entry_slippage + abs(exit_price - raw_exit) * p.qty,
                    p.funding, net, reason, p.funding_paid))
                p = None
        mark = balance
        if p is not None:
            # Conservative mark including estimated immediate exit cost.
            mark_exit = c.close * (1 - p.side * slip)
            mark += p.side * (mark_exit - p.entry) * p.qty - mark_exit * p.qty * fee
        marks.append(mark)
    return {
        **({"open_position": asdict(p) if p else None} if not flatten_end else {}),
        "metrics": _metrics(trades, marks, settings.initial_balance, exposed, end - start),
        "trades": [asdict(t) for t in trades],
        "equity_curve": marks,
    }


BASELINE = Strategy("ema_baseline")
CANDIDATES = (
    Strategy("ema_macd", 12, 26, True),
    Strategy("ema_macd_mtf4", 12, 26, True, 4),
    Strategy("ema_macd_slow_mtf4", 20, 40, True, 4),
)


def _aggregate(folds, key, initial):
    """Chain independent flat-start test segments; rescale marks and costs."""
    balance = initial
    peak = initial
    drawdown = 0.0
    trades = wins = 0
    fees = slippage = funding = gain = loss = 0.0
    for fold in folds:
        result = fold[key]
        scale = balance / initial
        if scale <= 0:
            break
        for mark in result["equity_curve"]:
            value = scale * mark
            peak = max(peak, value)
            drawdown = max(drawdown, (peak - value) / peak)
        m = result["metrics"]
        for trade in result["trades"]:
            pnl = scale * trade["net_pnl"]
            gain += max(0, pnl)
            loss += max(0, -pnl)
        trades += m["trades"]
        wins += m["wins"]
        fees += scale * m["fees"]
        slippage += scale * m["slippage_estimate"]
        funding += scale * m["funding_stress"]
        balance = scale * m["ending_balance"]
    return {
        "test_trades": trades,
        "test_win_rate_pct": 100 * wins / trades if trades else None,
        "test_net_pnl": balance - initial,
        "test_return_pct": 100 * (balance / initial - 1),
        "test_close_mark_drawdown_pct": 100 * drawdown,
        "test_profit_factor": gain / loss if loss else None,
        "modeled_fees": fees,
        "modeled_slippage_estimate": slippage,
        "modeled_funding_stress": funding,
    }


def walk_forward(candles: Sequence[Candle], settings: ReplaySettings,
                 train_bars: int, test_bars: int, min_training_trades: int = 5,
                 candidates: Sequence[Strategy] = CANDIDATES) -> dict:
    """Select candidates on rolling training windows; compare untouched test segments.

    The candidate grid and objective are fixed before evaluation. A candidate
    is eligible only if training has sufficient trades and positive
    return-minus-close-mark-drawdown. Otherwise the research model abstains.
    Test windows never overlap; each fold begins and ends flat.
    """
    validate_candles(candles)
    if train_bars < 1 or test_bars < 1 or train_bars + test_bars > len(candles) or min_training_trades < 1:
        raise ValueError("Need at least one complete training and test window")
    if len({s.name for s in candidates}) != len(candidates) or any(s.name in (BASELINE.name, "abstain") for s in candidates):
        raise ValueError("Candidate names must be unique and non-reserved")
    streams = {s.name: close_decisions(candles, s) for s in (BASELINE, *candidates)}
    streams["abstain"] = [0] * len(candles)
    folds = []
    for test_start in range(train_bars, len(candles) - test_bars + 1, test_bars):
        train_start = test_start - train_bars
        test_end = test_start + test_bars
        training = {}
        eligible = []
        for candidate in candidates:
            m = _replay_segment(candles, streams[candidate.name], settings, train_start, test_start)["metrics"]
            score = m["return_pct"] - m["close_mark_drawdown_pct"]
            training[candidate.name] = {
                "trades": m["trades"], "score": score, "return_pct": m["return_pct"],
                "close_mark_drawdown_pct": m["close_mark_drawdown_pct"],
            }
            if m["trades"] >= min_training_trades and score > 0:
                eligible.append((score, candidate.name))
        selected = max(eligible, key=lambda p: (p[0], p[1]))[1] if eligible else "abstain"
        baseline_result = _replay_segment(candles, streams[BASELINE.name], settings, test_start, test_end)
        candidate_result = _replay_segment(candles, streams[selected], settings, test_start, test_end)
        folds.append({
            "train_start": train_start, "train_end_exclusive": test_start,
            "test_start": test_start, "test_end_exclusive": test_end,
            "selected_from_training": selected, "training": training,
            "baseline": baseline_result, "selected": candidate_result,
        })
    return {
        "model": "offline, unleveraged, one position, flat-reset folds",
        "baseline": _aggregate(folds, "baseline", settings.initial_balance),
        "selected": _aggregate(folds, "selected", settings.initial_balance),
        "folds": folds,
        "ignored_trailing_bars": len(candles) - folds[-1]["test_end_exclusive"],
    }


def stress_fixed_selection(candles, settings, fold_plan, candidates=CANDIDATES):
    """Re-run known fold selections at alternative costs, without retuning."""
    validate_candles(candles)
    streams = {s.name: close_decisions(candles, s) for s in (BASELINE, *candidates)}
    streams["abstain"] = [0] * len(candles)
    folds = []
    previous_end = None
    for fold in fold_plan:
        start, end = fold["test_start"], fold["test_end_exclusive"]
        name = fold["selected_from_training"]
        if not 0 <= start < end <= len(candles) or (previous_end is not None and start != previous_end):
            raise ValueError("Invalid or non-contiguous stress fold plan")
        if name not in streams:
            raise ValueError("Unknown selected strategy")
        previous_end = end
        folds.append({
            "baseline": _replay_segment(candles, streams[BASELINE.name], settings, start, end),
            "selected": _replay_segment(candles, streams[name], settings, start, end),
        })
    return {
        "baseline": _aggregate(folds, "baseline", settings.initial_balance),
        "selected": _aggregate(folds, "selected", settings.initial_balance),
    }


def synthetic_candles(count: int = 2400, seed: int = 42) -> list[Candle]:
    """Deterministic fabricated sample for smoke tests, never evidence of an edge."""
    if count < 2:
        raise ValueError("Need at least two synthetic bars")
    rng = random.Random(seed)
    result = []
    price = 100.0
    for i in range(count):
        open_price = price
        drift = (0.0007, -0.0007, 0.0, 0.0002)[(i // 200) % 4]
        price = max(1.0, open_price * math.exp(drift + rng.gauss(0, 0.004)))
        high = max(open_price, price) * (1 + rng.random() * 0.002)
        low = min(open_price, price) * (1 - rng.random() * 0.002)
        result.append(Candle(1_700_000_000_000 // 300000 * 300000 + i * 300000,
                             open_price, high, low, price, 1000 + rng.random() * 500))
    return result
