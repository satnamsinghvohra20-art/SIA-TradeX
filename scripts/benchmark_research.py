"""Repeatable local synthetic research benchmarks, not exchange latency."""
from concurrent.futures import ThreadPoolExecutor
from statistics import median
from threading import Barrier, Lock
from time import perf_counter, sleep
import json

from core.cache import TTLCache
from core.replay import CANDIDATES, close_decisions, synthetic_candles


def fake_refresh(cached):
    cache = TTLCache()
    barrier = Barrier(16)
    lock = Lock()
    calls = 0

    def loader():
        nonlocal calls
        with lock:
            calls += 1
        # Stand-in for network wait. No network or exchange is used.
        sleep(.015)
        return 42

    def client(_):
        barrier.wait()
        return cache.get("same-key", 2, loader) if cached else loader()

    start = perf_counter()
    with ThreadPoolExecutor(max_workers=16) as pool:
        assert list(pool.map(client, range(16))) == [42] * 16
    return {"loader_calls": calls, "wall_ms": (perf_counter() - start) * 1000}


def main():
    raw = [fake_refresh(False) for _ in range(3)]
    cached = [fake_refresh(True) for _ in range(3)]
    count = 50000
    data = synthetic_candles(count)
    times = []
    for _ in range(3):
        start = perf_counter()
        for strategy in CANDIDATES:
            signals = close_decisions(data, strategy)
            assert len(signals) == count
        times.append((perf_counter() - start) * 1000)
    print(json.dumps({
        "scope": "local synthetic microbenchmark, not exchange/production latency",
        "concurrent_clients": 16,
        "uncached_loader_calls": [r["loader_calls"] for r in raw],
        "cached_loader_calls": [r["loader_calls"] for r in cached],
        "uncached_median_wall_ms": round(median(r["wall_ms"] for r in raw), 2),
        "cached_median_wall_ms": round(median(r["wall_ms"] for r in cached), 2),
        "decision_bars_per_strategy": count,
        "decision_strategies": len(CANDIDATES),
        "decision_compute_median_ms": round(median(times), 2),
        "note": "Concurrent mock loads may have similar wall time; cache reduces duplicate work, not necessarily end-to-end latency."
    }, indent=2))


if __name__ == "__main__":
    main()
