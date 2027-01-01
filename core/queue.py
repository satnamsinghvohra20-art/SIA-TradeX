"""
SIA-TradeX: Core Signal Aggregation Queue
Manages incoming multi-source signals, deduplication, merging, and prioritization.
"""

import time
import math
import threading
from collections import defaultdict
from typing import List, Dict, Any, Optional
from core.models import Signal


class SignalQueue:
    STALE_SEC: int = 600  # Drop general signals older than 10 minutes
    FAST_STALE_SEC = 15
    MAX_PENDING = 512
    MAX_MERGED_SCORE = 8

    def _fresh(self, sig, now):
        ttl = self.FAST_STALE_SEC if sig.manual or sig.source in ("quant_scalper", "liq_sniper") else self.STALE_SEC
        return math.isfinite(sig.ts) and 0 <= now - sig.ts < ttl

    def __init__(self):
        self._lock = threading.Lock()
        self._pending: Dict[str, List[Signal]] = defaultdict(list)
        self._manual: List[Signal] = []

    def add(self, sig: Signal):
        with self._lock:
            now = time.time()
            if not self._fresh(sig, now):
                return
            if sig.manual:
                self._manual = [s for s in self._manual if self._fresh(s, now)]
                self._manual.append(sig)
                self._manual = self._manual[-self.MAX_PENDING:]
            else:
                # A repeated source is one piece of evidence, not independent votes.
                group = [s for s in self._pending[sig.symbol] if self._fresh(s, now)]
                match = next((s for s in group if (s.direction, s.source) ==
                              (sig.direction, sig.source)), None)
                if match is not None and match.ts > sig.ts:
                    return
                group = [s for s in group if (s.direction, s.source) != (sig.direction, sig.source)]
                group.append(sig)
                self._pending[sig.symbol] = group
                if sum(len(v) for v in self._pending.values()) > self.MAX_PENDING:
                    oldest_symbol, oldest = min(
                        ((sym, s) for sym, signals in self._pending.items() for s in signals),
                        key=lambda pair: pair[1].ts)
                    self._pending[oldest_symbol].remove(oldest)
                    if not self._pending[oldest_symbol]:
                        del self._pending[oldest_symbol]

    def pop_manual(self) -> List[Signal]:
        with self._lock:
            items = [s for s in self._manual if self._fresh(s, time.time())]
            self._manual.clear()
            return items

    def flush_merged(self) -> List[Dict[str, Any]]:
        """
        Groups pending signals by symbol and direction, summing scores and merging reasons.
        Consumed signals are cleared from pending.
        """
        results = []
        now = time.time()
        with self._lock:
            for symbol, signals in list(self._pending.items()):
                # Filter out stale signals
                active = [s for s in signals if self._fresh(s, now)]
                if not active:
                    self._pending.pop(symbol, None)
                    continue

                for direction in ("LONG", "SHORT"):
                    group = [s for s in active if s.direction == direction]
                    if not group:
                        continue

                    # Sum scores up to maximum sensible cap
                    merged_score = min(self.MAX_MERGED_SCORE, sum(max(0, s.score) for s in group))
                    reasons = [s.reason for s in group]
                    sources = sorted({s.source for s in group})
                    raw_events = [s.raw_event for s in group if s.raw_event]

                    results.append({
                        "symbol": symbol,
                        "direction": direction,
                        "score": merged_score,
                        "reasons": reasons,
                        "sources": sources,
                        "raw_events": raw_events,
                    })

                self._pending.pop(symbol, None)

        return sorted(results, key=lambda item: (-item["score"], item["symbol"], item["direction"]))

    def pending_count(self) -> int:
        with self._lock:
            return sum(len(v) for v in self._pending.values()) + len(self._manual)

    def clear(self, symbol: Optional[str] = None):
        with self._lock:
            if not symbol or symbol == "ALL":
                self._pending.clear()
                self._manual.clear()
            else:
                self._pending.pop(symbol, None)
                self._manual = [s for s in self._manual if s.symbol != symbol]
