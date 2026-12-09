"""Reply-time recorder (review: median webhook reply time). Each text message that reaches an answer records its
wall-clock duration (model call included). /admin/status exposes count, median, p90 and the last value. In memory
and per process: it resets on redeploy, so the honest median only exists after live traffic, and Railway runs one
process so nothing is sharded. No chat ids or text are stored, only durations."""
from __future__ import annotations

import statistics
import time
from collections import deque


class Latency:
    def __init__(self, keep: int = 500):
        self._d: deque[float] = deque(maxlen=keep)

    def start(self) -> float:
        return time.monotonic()

    def record(self, t0: float) -> float:
        ms = (time.monotonic() - t0) * 1000
        self._d.append(ms)
        return ms

    def stats(self) -> dict:
        d = sorted(self._d)
        if not d:
            return {"count": 0}
        p90 = d[min(len(d) - 1, int(len(d) * 0.9))]
        return {"count": len(d), "median_ms": int(statistics.median(d)), "p90_ms": int(p90), "last_ms": int(d[-1])}
