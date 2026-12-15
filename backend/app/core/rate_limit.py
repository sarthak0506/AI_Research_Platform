"""Sliding-window rate limiter on Valkey sorted sets (one member per request)."""

import time
import uuid
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    remaining: int
    retry_after_s: int


class SlidingWindowLimiter:
    def __init__(self, client: Any, prefix: str = "rl") -> None:
        """``client`` is an async Valkey client (or any object with the same pipeline API)."""
        self.client = client
        self.prefix = prefix

    async def hit(
        self, key: str, limit: int, window_s: int, now: float | None = None
    ) -> RateLimitResult:
        """Record one request for ``key`` and say whether it is within ``limit`` per window."""
        current = time.time() if now is None else now
        name = f"{self.prefix}:{key}"
        pipe = self.client.pipeline(transaction=True)
        pipe.zremrangebyscore(name, 0, current - window_s)
        pipe.zadd(name, {f"{current:.6f}:{uuid.uuid4().hex[:8]}": current})
        pipe.zcard(name)
        pipe.zrange(name, 0, 0, withscores=True)
        pipe.expire(name, window_s + 1)
        _, _, count, oldest, _ = await pipe.execute()
        if int(count) <= limit:
            return RateLimitResult(True, limit - int(count), 0)
        oldest_score = float(oldest[0][1]) if oldest else current
        retry = max(1, int(oldest_score + window_s - current) + 1)
        return RateLimitResult(False, 0, retry)
