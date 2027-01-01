"""Pure paper-trading admission and fee arithmetic; no broker access."""
from math import isfinite
from typing import Optional


def positive(value: Optional[float]) -> bool:
    return value is not None and isfinite(value) and value > 0


def fresh_quote(bid, ask, received_at, now, max_age=5.0):
    return (
        positive(bid) and positive(ask) and bid <= ask
        and isfinite(received_at) and 0 <= now - received_at <= max_age
    )


def net_closed_pnl(gross_pnl, entry_notional, exit_notional, fee_rate):
    """Allocate entry and exit fees to each closed slice of a position."""
    return gross_pnl - fee_rate * (entry_notional + exit_notional)


def admission_reason(*, symbol, direction, size, equity, price, atr,
                     stop, target, leverage, fee_rate, risk_pct, min_size,
                     max_size, positions, max_positions, max_per_symbol,
                     max_heat, correlation_groups, correlation_limit):
    """Returns an empty string if all hard paper-admission rules pass."""
    if direction not in ("LONG", "SHORT") or not symbol:
        return "Invalid symbol or direction"
    if not all(positive(v) for v in (size, equity, price, atr, stop, target, leverage)):
        return "Invalid or incomplete price, ATR, size or equity"
    if not isfinite(fee_rate) or fee_rate < 0 or not positive(risk_pct):
        return "Invalid cost or risk configuration"
    if (not all(positive(v) for v in (min_size, max_size, max_positions, max_per_symbol))
            or min_size > max_size or not 0 < max_heat <= 1 or not 0 < correlation_limit <= 1):
        return "Invalid exposure configuration"
    if not min_size <= size <= max_size:
        return "Position size outside configured bounds"
    if not (stop < price < target if direction == "LONG" else target < price < stop):
        return "Invalid stop/target geometry"
    positions = list(positions)
    if len(positions) >= max_positions:
        return "Open position cap"
    same_symbol = [p for p in positions if p.symbol == symbol]
    if len(same_symbol) >= max_per_symbol:
        return "Per-symbol position cap"
    if any(p.direction != direction for p in same_symbol):
        return "Conflicting exposure on the same symbol"
    if any(not positive(p.usdt_size) for p in positions):
        return "Invalid existing exposure"
    if sum(p.usdt_size for p in positions) + size > equity * max_heat:
        return "Portfolio heat cap"
    for members in correlation_groups.values():
        if symbol in members:
            exposure = sum(p.usdt_size for p in positions
                           if p.symbol in members and p.direction == direction)
            if exposure + size > equity * correlation_limit:
                return "Correlation exposure cap"
    qty = size * leverage / price
    stop_cost = abs(stop - price) * qty + fee_rate * qty * (price + stop)
    target_net = net_closed_pnl(abs(target - price) * qty,
                                qty * price, qty * target, fee_rate)
    if stop_cost > equity * risk_pct / 100:
        return "Estimated stop loss plus fees exceeds per-trade risk budget"
    if target_net <= 0:
        return "First target does not cover estimated round-trip fees"
    return ""
