"""On-demand, read-only hourly breakout reconstruction. Never touches an account."""

from __future__ import annotations

import time

from core.breakout_model import (
    GAP,
    HORIZON,
    LOOKBACK,
    MODEL_PATH,
    SYMBOLS,
    Model,
    check_bars,
    plan,
    utc,
)
from core.hourly_study import SLOW
from core.perp_history import HOUR
from core.replay import Candle, _replay_segment


def observe(symbol, bars, model, now_ms):
    """Inspect a bounded rolling replay, using completed candles only."""
    if symbol not in SYMBOLS:
        raise ValueError("Untrained symbol")
    boundary = now_ms // HOUR * HOUR
    if any(b.timestamp > boundary for b in bars):
        raise ValueError("Future data")
    bars = [b for b in bars if b.timestamp < boundary]
    if len(bars) < LOOKBACK + GAP + HORIZON + 2:
        raise ValueError("Insufficient history")
    check_bars(bars)
    if bars[-1].timestamp + HOUR != boundary or bars[-1].volume <= 0:
        raise ValueError("Missing or stale close")
    if boundary <= model.cutoff_ms:
        raise ValueError("No completed post-training bar")
    start = max(LOOKBACK + 1, (model.cutoff_ms - bars[0].timestamp) // HOUR)
    signals, exits, notes = plan(bars, model, start)
    account = _replay_segment(
        bars, signals, SLOW, start, len(bars), exit_profiles=exits, flatten_end=False
    )
    last = len(bars) - 1
    position = account["open_position"]
    result = {
        "symbol": symbol,
        "as_of": utc(boundary),
        "action": "WAIT",
        "close": bars[-1].close,
        "next_range": {
            "low": min(b.low for b in bars[-LOOKBACK:]),
            "high": max(b.high for b in bars[-LOOKBACK:]),
        },
        "reason": "No fresh 20-day breakout after the 24-hour spacing rule.",
    }
    trade = account["trades"][-1] if account["trades"] else None
    if trade and trade["exit_index"] == last:
        result.update(
            action="EXIT",
            reason="Simulated exit on the last closed bar.",
            exit={"reason": trade["exit_reason"], "price": trade["exit_price"]},
        )
    if position:
        i = position["index"] - 1
        result.update(
            action="HOLD",
            reason="The simulated position is still within its exit limits.",
            entry=position["entry"],
            stop=position["stop"],
            target=position["target"],
        )
    elif signals[last]:
        i = last
        result.update(
            action="PAPER ENTRY",
            reason="New breakout cleared the model hurdle. "
            "The simulation assumes a fill at the next hourly open.",
        )
    else:
        if last in notes:
            result["decision"] = notes[last]
            if result["action"] == "WAIT":
                result["reason"] = notes[last]["reason"] + "."
        return result
    entry_time = bars[i].timestamp + HOUR
    profile = exits[i]
    result.update(
        direction="LONG" if signals[i] > 0 else "SHORT",
        decision=notes[i],
        entry_time=utc(entry_time),
        stop_pct=profile.stop_pct * 100,
        target_pct=profile.target_pct * 100,
        expiry=utc(entry_time + profile.max_bars * HOUR),
    )
    return result


def read_shadow(market, now_ms=None, model_path=MODEL_PATH):
    """Load only public hourly data. A failed market cannot mask the other market."""
    now_ms = time.time_ns() // 1_000_000 if now_ms is None else now_ms
    boundary = now_ms // HOUR * HOUR
    result = {"mode": "observation only", "expires_ms": boundary + HOUR, "markets": []}
    try:
        model = Model.load(model_path)
        result.update(examples=model.n, training_cutoff=utc(model.cutoff_ms))
    except (OSError, ValueError, TypeError, OverflowError):
        result["message"] = "WAIT · Model missing or invalid."
        return result
    for symbol in SYMBOLS:
        try:
            # A separate cache key for each end time prevents reusing a partial
            # candle cached just before the hour changed.
            rows = market.klines(symbol, "1h", limit=1000, end_time=boundary - 1)
            bars = [
                Candle(r["time"], r["open"], r["high"], r["low"], r["close"], r["volume"]) for r in rows
            ]
            item = observe(symbol, bars, model, now_ms)
        except (AttributeError, OSError, ValueError, TypeError, KeyError, ArithmeticError, RuntimeError):
            item = {
                "symbol": symbol,
                "action": "WAIT",
                "reason": "Fresh, complete post-training history unavailable.",
            }
        result["markets"].append(item)
    return result
