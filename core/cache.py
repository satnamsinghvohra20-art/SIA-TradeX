"""Small bounded TTL cache with per-key single-flight refresh."""
from collections import OrderedDict
from threading import Lock
from time import monotonic


class TTLCache:
    def __init__(self, capacity=512, clock=monotonic):
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self._capacity = capacity
        self._clock = clock
        self._data = OrderedDict()
        self._lock = Lock()
        self._stripes = [Lock() for _ in range(32)]

    def _lookup(self, key, ttl):
        with self._lock:
            item = self._data.get(key)
            if item is None or self._clock() - item[1] >= ttl:
                return False, None
            self._data.move_to_end(key)
            return True, item[0]

    def peek(self, key, ttl):
        return self._lookup(key, ttl)[1]

    def get(self, key, ttl, loader):
        hit, value = self._lookup(key, ttl)
        if hit:
            return value
        # Bound the lock count and avoid duplicate concurrent refreshes.
        with self._stripes[hash(key) % len(self._stripes)]:
            hit, value = self._lookup(key, ttl)
            if hit:
                return value
            started = self._clock()
            value = loader()
            with self._lock:
                self._data[key] = (value, started)
                self._data.move_to_end(key)
                while len(self._data) > self._capacity:
                    self._data.popitem(last=False)
            return value
