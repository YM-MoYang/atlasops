"""Thread-safe sliding-window rate limiter for per-user API throttling."""

from __future__ import annotations

import math
import os
import time
from collections import deque
from dataclasses import dataclass
from threading import Lock

from fastapi import HTTPException

from atlasops.access import UserContext


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    remaining: int
    retry_after_seconds: int = 0


class SlidingWindowRateLimiter:
    def __init__(self, *, window_seconds: float = 60.0) -> None:
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = {}
        self._lock = Lock()

    def check(
        self,
        key: str,
        *,
        limit: int,
        now: float | None = None,
    ) -> RateLimitDecision:
        if limit <= 0:
            return RateLimitDecision(allowed=True, remaining=0)
        ts = time.monotonic() if now is None else now
        cutoff = ts - self.window_seconds
        with self._lock:
            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, math.ceil(bucket[0] + self.window_seconds - ts))
                return RateLimitDecision(
                    allowed=False,
                    remaining=0,
                    retry_after_seconds=retry_after,
                )
            bucket.append(ts)
            return RateLimitDecision(
                allowed=True,
                remaining=max(0, limit - len(bucket)),
            )

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


DEFAULT_RATE_LIMITER = SlidingWindowRateLimiter(window_seconds=60.0)


def enforce_rate_limit(context: UserContext, *, scope: str) -> None:
    limit = int(os.getenv("ATLASOPS_RATE_LIMIT_RPM", "0"))
    if limit <= 0:
        return
    key = f"{context.tenant_id}:{context.user_id}:{scope}"
    decision = DEFAULT_RATE_LIMITER.check(key, limit=limit)
    if not decision.allowed:
        raise HTTPException(
            status_code=429,
            detail="rate limit exceeded",
            headers={"Retry-After": str(decision.retry_after_seconds)},
        )
