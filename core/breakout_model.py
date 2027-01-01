"""Train a small, interpretable breakout filter on completed hourly candles.

The model estimates two hypothetical net returns, in percentage points of
entry notional. These are noisy regression estimates, never win probabilities.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from core.hourly_study import SLOW, SWING, _events
from core.perp_history import HOUR
from core.replay import _replay_segment, validate_candles

LOOKBACK = 480
GAP = 24
PROFILES = {"shorter": SWING, "longer": SLOW}
HORIZON = max(p.max_bars for p in PROFILES.values())
MIN_EDGE = 0.14  # extra percentage points beyond costs already in the labels
FEATURES = (
    "direction",
    "one_day_trend",
    "one_week_trend",
    "trend_efficiency",
    "realized_volatility",
    "volatility_ratio",
    "relative_volume",
    "break_distance",
    "closing_strength",
    "range_expansion",
)
MODEL_PATH = Path(__file__).resolve().parents[1] / "models" / "breakout.json"
SYMBOLS = ("BTCUSDT", "ETHUSDT")
VERSION = "hourly-breakout-ridge-v1"


def utc(ts):
    return datetime.fromtimestamp(ts / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def check_bars(bars):
    if validate_candles(bars) != HOUR or bars[0].timestamp % HOUR:
        raise ValueError("Expected contiguous UTC-aligned hourly bars")


def breakout_events(bars):
    """Match the original 20-day breakout rule, excluding the current high/low."""
    check_bars(bars)
    n = len(bars)
    if n <= LOOKBACK:
        return [0] * n
    view = np.lib.stride_tricks.sliding_window_view
    high = view(np.array([b.high for b in bars[:-1]]), LOOKBACK).max(axis=1)
    low = view(np.array([b.low for b in bars[:-1]]), LOOKBACK).min(axis=1)
    close = np.array([b.close for b in bars[LOOKBACK:]])
    raw = (close > high).astype(int) - (close < low).astype(int)
    return _events([0] * LOOKBACK + raw.tolist(), GAP)


def features(bars, i, side):
    if i < LOOKBACK or side not in (-1, 1):
        raise ValueError("Insufficient history or invalid side")
    prev = bars[i - LOOKBACK : i]
    bar = bars[i]
    closes = np.array([x.close for x in prev[-168:]] + [bar.close], dtype=float)
    returns = np.diff(np.log(closes))
    std = max(float(returns.std()), 1e-8)
    day = returns[-24:]
    volume = sum(c.volume for c in prev[-168:]) / 168
    mean_range = sum(c.high - c.low for c in prev[-24:]) / 24
    boundary = max(c.high for c in prev) if side == 1 else min(c.low for c in prev)
    width = max(bar.high - bar.low, bar.close * 1e-8)
    values = (
        side,
        side * float(day.sum()) / (std * math.sqrt(24)),
        side * float(returns.sum()) / (std * math.sqrt(168)),
        abs(float(returns.sum())) / max(float(np.abs(returns).sum()), 1e-8),
        math.log(std),
        float(day.std()) / std,
        math.log1p(bar.volume / max(volume, 1e-8)),
        side * (bar.close - boundary) / (bar.close * std),
        side * (2 * bar.close - bar.high - bar.low) / width,
        width / max(mean_range, bar.close * 1e-8),
    )
    if not all(math.isfinite(v) for v in values):
        raise ValueError("Non-finite input")
    return np.asarray(values, dtype=float)


@dataclass(frozen=True)
class Example:
    market: str
    signal_ms: int
    label_end_ms: int
    x: tuple
    y: tuple


def training_rows(market, bars, rates, cutoff):
    """Purge the full 14-day horizon and one hour before each fit boundary."""
    if market not in SYMBOLS or not bars or len(bars) != len(rates) or cutoff % HOUR:
        raise ValueError("Unsupported market, misaligned rates or cutoff")
    end = (cutoff - bars[0].timestamp) // HOUR
    if end > len(bars) or end <= LOOKBACK + HORIZON + 1:
        raise ValueError("Cutoff outside available history")
    # Slice before even constructing a feature or label.
    bars, rates = bars[:end], rates[:end]
    if not all(math.isfinite(x) and abs(x) < 1 for x in rates):
        raise ValueError("Invalid funding")
    events = breakout_events(bars)
    rows = []
    for i in range(LOOKBACK, end - HORIZON - 1):
        side = events[i]
        if not side or bars[i].volume <= 0 or bars[i + 1].volume <= 0:
            continue
        outcomes = []
        for config in PROFILES.values():
            # Each candidate is labeled in isolation, without using its
            # outcome to decide whether to sample the next candidate.
            series = bars[i : i + HORIZON + 1]
            result = _replay_segment(
                series,
                [side] + [0] * HORIZON,
                config,
                1,
                len(series),
                rates[i : i + HORIZON + 1],
                flatten_end=False,
            )
            if result["open_position"] or len(result["trades"]) != 1:
                raise ValueError("Unresolved training outcome")
            (trade,) = result["trades"]
            notional = config.initial_balance * config.allocation / (1 + config.fee_bps / 10000)
            outcomes.append(100 * trade["net_pnl"] / notional)
        rows.append(
            Example(
                market,
                bars[i].timestamp,
                bars[i + HORIZON].timestamp + HOUR,
                tuple(features(bars, i, side)),
                tuple(outcomes),
            )
        )
    return rows


@dataclass(frozen=True)
class Model:
    version: str
    columns: list
    cutoff_ms: int
    n: int
    center: list
    scale: list
    intercept: list
    weights: list

    def __post_init__(self):
        d = len(FEATURES)
        if (
            self.version != VERSION
            or self.columns != list(FEATURES)
            or type(self.cutoff_ms) is not int
            or self.cutoff_ms <= 0
            or self.cutoff_ms % HOUR
            or type(self.n) is not int
            or self.n < 50
        ):
            raise ValueError("Incompatible model metadata")
        for v, shape in (
            (self.center, (d,)),
            (self.scale, (d,)),
            (self.intercept, (2,)),
            (self.weights, (d, 2)),
        ):
            a = np.asarray(v)
            if a.shape != shape or a.dtype.kind not in "fiu" or not np.isfinite(a).all():
                raise ValueError("Invalid model coefficients")
        if min(self.scale) <= 0:
            raise ValueError("Invalid scale")

    @classmethod
    def load(cls, path=MODEL_PATH):
        return cls(**json.loads(Path(path).read_text(encoding="utf-8")))

    def score(self, x):
        x = np.asarray(x, dtype=float)
        if x.shape != (len(FEATURES),) or not np.isfinite(x).all():
            raise ValueError("Invalid model input")
        z = (x - self.center) / self.scale
        effects = np.clip(z, -3, 3)[:, None] * self.weights
        net = self.intercept + effects.sum(axis=0)
        if not np.isfinite(net).all():
            raise ValueError("Invalid estimate")
        idx = int(net.argmax())
        leaders = np.argsort(-np.abs(effects[:, idx]))[:3]
        abnormal = bool(np.max(np.abs(z)) > 6)
        edge = float(net[idx])
        profile = list(PROFILES)[idx] if not abnormal and edge > MIN_EDGE else None
        return {
            "profile": profile,
            "estimated_net_pct": dict(zip(PROFILES, net.tolist())),
            "reason": (
                "Unusual market conditions"
                if abnormal
                else "Model hurdle cleared"
                if profile
                else "Estimated edge too small"
            ),
            "effects_pct": {FEATURES[j]: float(effects[j, idx]) for j in leaders},
        }


def fit(rows, cutoff):
    if len(rows) < 50 or any(
        r.market not in SYMBOLS or r.label_end_ms >= cutoff or r.signal_ms >= r.label_end_ms
        for r in rows
    ):
        raise ValueError("Need 50 or more fully matured outcomes strictly before the cutoff")
    x = np.array([r.x for r in rows], dtype=float)
    y = np.array([r.y for r in rows], dtype=float)
    if x.shape != (len(rows), len(FEATURES)) or y.shape != (len(rows), 2):
        raise ValueError("Unexpected training dimensions")
    if not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError("Invalid training values")
    center = x.mean(axis=0)
    scale = x.std(axis=0)
    scale[scale < 1e-8] = 1
    z = np.clip((x - center) / scale, -3, 3)
    bias = y.mean(axis=0)
    means = z.mean(axis=0)
    z -= means
    # Fixed L2 shrinkage. Do not search coefficients or thresholds on the test.
    weights = np.linalg.solve(z.T @ z + len(rows) * np.eye(len(FEATURES)), z.T @ (y - bias))
    return Model(
        VERSION,
        list(FEATURES),
        cutoff,
        len(rows),
        center.tolist(),
        scale.tolist(),
        (bias - means @ weights).tolist(),
        weights.tolist(),
    )


def plan(bars, model, start, *, baseline=False):
    """Return signal stream, locked exit profiles and explanations for the test period."""
    if not 0 < start < len(bars) or bars[start].timestamp < model.cutoff_ms:
        raise ValueError("Cannot evaluate before the model cutoff")
    source = breakout_events(bars)
    signals = [0] * len(bars)
    profiles, explanations = {}, {}
    for i in range(start - 1, len(bars)):
        if not source[i] or not bars[i].volume:
            continue
        if baseline:
            profile = "longer"
        else:
            decision = model.score(features(bars, i, source[i]))
            explanations[i] = decision
            profile = decision["profile"]
        if profile:
            signals[i] = source[i]
            profiles[i] = PROFILES[profile]
    return signals, profiles, explanations
