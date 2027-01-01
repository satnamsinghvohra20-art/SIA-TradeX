"""Score the saved model on completed months after training, without refitting."""

import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from core.breakout_model import MODEL_PATH, SYMBOLS, Model, check_bars, plan, utc
from core.perp_history import FUNDING_INTERVAL, HOUR, midnight, parse_hourly
from core.shadow import observe
from scripts.crosscheck_btc import month_end
from scripts.forward_btc import MAX_BYTES, _read_public, months
from scripts.train_breakout import FINAL, evaluate, market_data, simulate

PUBLIC = "https://fapi.binance.com/fapi/v1/"


def api_month(folder, symbol, month, end, download, manifest):
    """Read public USD-M futures candles and historical funding, with no keys."""
    start = midnight(month + "-01")
    if symbol not in (*SYMBOLS, "SOLUSDT") or start < FINAL or end != month_end(month):
        raise ValueError("Invalid market or time span")

    def read(route, count):
        name = f"{symbol}-{route}-{month}.json"
        path = folder / name
        interval = "&interval=1h" if route == "klines" else ""
        url = f"{PUBLIC}{route}?symbol={symbol}{interval}&startTime={start}&endTime={end - 1}&limit=1000"
        if path.exists():
            if path.stat().st_size > MAX_BYTES:
                raise ValueError("Oversized data file")
            raw = path.read_bytes()
        elif download:
            raw = _read_public(url, MAX_BYTES)
        else:
            raise FileNotFoundError(f"Missing {name}. Use --download for public data.")
        rows = json.loads(raw)
        if not isinstance(rows, list) or len(rows) != count:
            raise ValueError(f"Incomplete public data for {name}")
        manifest[name] = hashlib.sha256(raw).hexdigest()
        return rows, path, raw

    prices, funding = (
        read("klines", (end - start) // HOUR),
        read("fundingRate", (end - start) // FUNDING_INTERVAL),
    )
    if any(row["symbol"] != symbol or row.get("rateType", "Regular") != "Regular" for row in funding[0]):
        raise ValueError("Mismatched funding market or rate type")
    candles = (
        {
            "timestamp": k[0],
            "open": k[1],
            "high": k[2],
            "low": k[3],
            "close": k[4],
            "volume": k[5],
            "close_time": k[6],
            "trades": k[8],
        }
        for k in prices[0]
    )
    # parse_hourly independently checks the eight-hour schedule and full coverage.
    rates = (
        {"funding_time": r["fundingTime"], "funding_rate": r["fundingRate"], "funding_interval_hours": 8}
        for r in funding[0]
    )
    result = parse_hourly(candles, rates, start, end)
    for _, path, raw in (prices, funding):
        if download and not path.exists():
            folder.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output:
                output.write(raw)
    return result


def check_dashboard(symbol, bars, model, offset, trades):
    """Compare each rolling observation with the uninterrupted simulation.

    Ignore the forced close at the end and the next fill beyond the test window.
    Differences are reported, never used to change the strategy.
    """
    entries = {t.entry_index: t for t in trades}
    exits = {t.exit_index: t for t in trades if t.exit_reason != "segment_end"}
    active = {
        i: t
        for t in trades
        for i in range(t.entry_index, t.exit_index + int(t.exit_reason == "segment_end"))
    }
    actions = Counter()
    differences = []
    for i in range(offset, len(bars)):
        boundary = bars[i].timestamp + HOUR
        try:
            item = observe(symbol, bars[i - 999 : i + 1], model, boundary)
        except ValueError:
            item = {"action": "UNAVAILABLE"}
        action = item["action"]
        actions[action] += 1
        entering = entries.get(i + 1)
        expected = active.get(i) or entering
        if (
            action == "UNAVAILABLE"
            or (action == "HOLD") != (i in active)
            or (i + 1 < len(bars) and (action == "PAPER ENTRY") != bool(entering))
            or item.get("exit", {}).get("reason") != (exits[i].exit_reason if i in exits else None)
            or (expected and item.get("direction") != ("LONG" if expected.side == 1 else "SHORT"))
        ):
            differences.append(utc(boundary))
    return {
        "hours": len(bars) - offset,
        "actions": dict(actions),
        "differences": len(differences),
        "first_differences": differences[:10],
    }


def forward(folder, through, download=False, verify_panel=False):
    model = Model.load()
    if model.cutoff_ms != FINAL:
        raise ValueError("Unexpected training cutoff")
    periods = [(m, end) for m, end in months(through, datetime.now(timezone.utc)) if end > FINAL]
    if not periods:
        raise ValueError("No new complete months")
    last = periods[-1][1]
    history, manifest, ledger, checks = {}, {}, [], {}
    for symbol in SYMBOLS:
        (bars, rates), _ = market_data(folder, symbol, download)
        offset = len(bars)
        for month, end in periods:
            extra, funding = api_month(folder, symbol, month, end, download, manifest)
            bars.extend(extra)
            rates.extend(funding)
        check_bars(bars)
        history[symbol] = bars, rates
        _, _, reasons = plan(bars, model, offset)
        result, _ = simulate(bars, rates, model, FINAL, last)
        if verify_panel:
            checks[symbol] = check_dashboard(symbol, bars, model, offset, result["trades"])
        for t in result["trades"]:
            ledger.append(
                {
                    "symbol": symbol,
                    "side": "long" if t.side > 0 else "short",
                    "entry_hour": utc(bars[t.entry_index].timestamp),
                    "exit_hour": utc(bars[t.exit_index].timestamp),
                    "entry": t.entry_price,
                    "exit": t.exit_price,
                    "exit_reason": t.exit_reason,
                    "net_usdt_paired": t.net_pnl / 2,
                    "decision": reasons[t.entry_index - 1],
                }
            )
    metrics = evaluate(history, model, FINAL, last)
    if len(periods) < 3:
        for result in metrics.values():
            result["paired"].pop("resampled_5th_95th_pct")
    return {
        "scope": "Historical simulation only. Refit held fixed. Flat at both endpoints.",
        "from": utc(FINAL),
        "until_exclusive": utc(last),
        "hours_per_market": (last - FINAL) // HOUR,
        "funding_events_per_market": (last - FINAL) // FUNDING_INTERVAL,
        "model_sha256": hashlib.sha256(MODEL_PATH.read_text(encoding="utf-8").encode()).hexdigest(),
        "input_sha256": manifest,
        "results": metrics,
        "panel_checks": checks,
        "trained_trades": sorted(ledger, key=lambda row: row["entry_hour"]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", required=True, help="Last complete UTC month (YYYY-MM)")
    parser.add_argument("--data-dir", type=Path, default=Path(".research-data"))
    parser.add_argument("--download", action="store_true")
    parser.add_argument(
        "--check-dashboard",
        action="store_true",
        help="Compare each rolling observation to the full replay",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            forward(args.data_dir, args.through, args.download, args.check_dashboard),
            indent=2,
            allow_nan=False,
        )
    )
