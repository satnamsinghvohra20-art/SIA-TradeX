"""Descriptive metrics on ordered, realized net paper PnL (not a backtest)."""
import math


def summarize(pnls):
    values = list(pnls)
    if not all(math.isfinite(p) for p in values):
        raise ValueError("PnL must be finite")
    wins = [p for p in values if p > 0]
    losses = [p for p in values if p < 0]
    gains, loss = math.fsum(wins), -math.fsum(losses)
    equity = peak = drawdown = 0.0
    for pnl in values:
        equity += pnl
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return {
        "closed_slices": len(values),
        "winning_slices": len(wins),
        "losing_slices": len(losses),
        "flat_slices": len(values) - len(wins) - len(losses),
        "net_pnl_usdt": round(math.fsum(values), 8),
        "win_rate_pct": round(100 * len(wins) / len(values), 2) if values else None,
        "profit_factor": round(gains / loss, 4) if loss else None,
        "mean_net_pnl_usdt": round(math.fsum(values) / len(values), 8) if values else None,
        "max_realized_drawdown_usdt": round(drawdown, 8),
    }
