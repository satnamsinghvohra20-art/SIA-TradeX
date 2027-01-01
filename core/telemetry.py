"""Bounded, process-local operational metrics for the paper research engine."""
from collections import Counter, deque
from math import ceil, isfinite
from threading import Lock
from time import monotonic


class ResearchTelemetry:
    PHASES = ("entry_path", "position_monitor", "signal_batch", "snapshot")

    def __init__(self, capacity=512):
        if capacity < 1:
            raise ValueError("Telemetry capacity must be positive")
        self._samples = {phase: deque(maxlen=capacity) for phase in self.PHASES}
        self._counts = Counter()
        self._rejections = Counter()
        self._lock = Lock()
        self._started = monotonic()

    def duration(self, phase, seconds):
        if phase not in self._samples or not isfinite(seconds) or seconds < 0:
            return
        with self._lock:
            self._samples[phase].append(seconds * 1000)
            self._counts[phase] += 1

    def record_admission(self, accepted, reason=""):
        with self._lock:
            self._counts["accepted" if accepted else "rejected"] += 1
            if not accepted:
                # Keep labels bounded even when a reason contains a dynamic balance.
                label = reason.split(" (", 1)[0][:100]
                if label not in self._rejections and len(self._rejections) >= 31:
                    label = "Other"
                self._rejections[label] += 1

    def record_error(self, phase):
        if phase not in self.PHASES:
            return
        with self._lock:
            self._counts[phase + "_errors"] += 1

    def snapshot(self):
        with self._lock:
            samples = {p: list(v) for p, v in self._samples.items()}
            counts = dict(self._counts)
            rejections = dict(self._rejections)
        timing = {}
        for phase, items in samples.items():
            ordered = sorted(items)
            n = len(ordered)
            timing[phase] = {
                "observations": counts.get(phase, 0),
                "samples": n,
                "p50_ms": round(ordered[ceil(.50*n)-1], 3) if n else None,
                "p95_ms": round(ordered[ceil(.95*n)-1], 3) if n else None,
                "max_ms": round(ordered[-1], 3) if n else None,
                "errors": counts.get(phase + "_errors", 0),
            }
        return {
            "uptime_seconds": round(monotonic() - self._started, 1),
            "accepted_entries": counts.get("accepted", 0),
            "rejected_entries": counts.get("rejected", 0),
            "rejection_reasons": rejections,
            "timing": timing,
        }
