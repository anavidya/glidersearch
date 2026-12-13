"""Fixed-window rate limiting, kept in memory in the API process.

Each client (API key if sent, else IP, hashed) gets N requests per minute per bucket.
Responses carry RateLimit-* headers; over the limit gets 429 + Retry-After.

One API process keeps one set of counters. Behind a load balancer with several
replicas, each replica counts separately; a shared store would be needed for one
global limit per client.
"""

from __future__ import annotations

import time
from dataclasses import dataclass


@dataclass
class Decision:
    allowed: bool
    limit: int
    remaining: int
    reset_in: int

    def headers(self) -> dict[str, str]:
        h = {"RateLimit-Limit": str(self.limit), "RateLimit-Remaining": str(max(0, self.remaining)),
             "RateLimit-Reset": str(self.reset_in)}
        if not self.allowed:
            h["Retry-After"] = str(self.reset_in)
        return h


class RateLimiter:
    def __init__(self, window: int = 60):
        self.window = window
        self._counts: dict[tuple[str, str], int] = {}
        self._window_start = 0

    def hit(self, client: str, bucket: str, limit: int) -> Decision:
        now = int(time.time())
        window_start = now - now % self.window
        if window_start != self._window_start:      # new window: forget the old counts
            self._counts.clear()
            self._window_start = window_start
        key = (bucket, client)
        count = self._counts.get(key, 0) + 1
        self._counts[key] = count
        reset_in = window_start + self.window - now
        return Decision(allowed=count <= limit, limit=limit, remaining=limit - count, reset_in=reset_in)
