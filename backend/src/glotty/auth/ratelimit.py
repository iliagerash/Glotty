"""
Rate limits for the auth endpoints, per IP and per account: a sliding window
of attempt times in memory. One API process serves everything, so in-process
state is enough; with several processes it would move to Postgres or Redis.
"""

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_s: float) -> float | None:
        """Records an attempt; returns None if allowed, else the seconds until one is."""
        t = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= t - window_s:
                q.popleft()
            if len(q) >= limit:
                return q[0] + window_s - t
            q.append(t)
            return None

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)


limiter = RateLimiter()

# (attempts, window in seconds)
LOGIN_PER_IP = (30, 15 * 60)
LOGIN_PER_ACCOUNT = (10, 15 * 60)
REGISTER_PER_IP = (10, 60 * 60)
EMAIL_PER_ACCOUNT = (3, 60 * 60)
EMAIL_PER_IP = (10, 60 * 60)
