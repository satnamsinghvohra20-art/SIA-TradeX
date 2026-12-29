"""Small bounded TTL cache with per-key single-flight refresh."""
from collections import Counter, OrderedDict
from threading import Lock
from time import monotonic


class TTLCache:
    def __init__(self, capacity=512, clock=monotonic):
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self._capacity = capacity
        self._clock = clock
        self._data = OrderedDict()
        self._stats = Counter()
        self._lock = Lock()
        self._stripes = [Lock() for _ in range(32)]

    def _lookup(self, key, ttl, counted=False, coalesced=False):
        with self._lock:
            item = self._data.get(key)
            if counted:
                self._stats["requests"] += 1
            if item is None or self._clock() - item[1] >= ttl:
                if counted:
                    self._stats["misses"] += 1
                return False, None
            if counted:
                self._stats["hits"] += 1
            if coalesced:
                self._stats["coalesced_hits"] += 1
            self._data.move_to_end(key)
            return True, item[0]

    def peek(self, key, ttl):
        return self._lookup(key, ttl)[1]

    def get(self, key, ttl, loader):
        hit, value = self._lookup(key, ttl, counted=True)
        if hit:
            return value
        # Bound the lock count and avoid duplicate concurrent refreshes.
        with self._stripes[hash(key) % len(self._stripes)]:
            hit, value = self._lookup(key, ttl, coalesced=True)
            if hit:
                return value
            started = self._clock()
            try:
                value = loader()
            except Exception:
                with self._lock:
                    self._stats["loader_errors"] += 1
                    self._stats["refreshes"] += 1
                raise
            with self._lock:
                self._stats["refreshes"] += 1
                if value is None:
                    self._stats["empty_refreshes"] += 1
                self._data[key] = (value, started)
                self._data.move_to_end(key)
                while len(self._data) > self._capacity:
                    self._data.popitem(last=False)
                    self._stats["evictions"] += 1
            return value

    def stats(self):
        with self._lock:
            return {
                **{k: self._stats[k] for k in ("requests", "hits", "misses", "coalesced_hits",
                        "refreshes", "empty_refreshes", "loader_errors", "evictions")},
                "entries": len(self._data),
                "capacity": self._capacity,
            }
