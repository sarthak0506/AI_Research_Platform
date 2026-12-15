"""Per-model circuit breaker shared by all API/worker processes via Valkey (spec §15.4).

Opens after 5 consecutive failures, on a 429 whose reset is more than 60 s away, or until the
daily reset when the daily quota is exhausted. Cool-down starts at 60 s and doubles on each
re-open up to 15 min. After the cool-down exactly one caller gets a half-open probe (an atomic
``SET NX`` lease); its success closes the breaker, its failure re-opens it with a doubled cool-down.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from app.observability.metrics import BREAKER_CODES, BREAKER_STATE

FAILURE_THRESHOLD = 5
RATE_LIMIT_OPEN_THRESHOLD_S = 60.0
BASE_COOLDOWN_S = 60.0
MAX_COOLDOWN_S = 900.0
KEY_TTL_S = 2 * 24 * 3600  # breaker state expires; a daily reset is the longest window
PROBE_LEASE_S = 120

Status = Literal["closed", "open", "half_open"]


@dataclass(frozen=True)
class BreakerState:
    status: Status
    failures: int
    cooldown_s: float
    open_until: float


class CircuitBreaker:
    def __init__(self, client: Any, clock: Callable[[], float] = time.time) -> None:
        self.client = client
        self.clock = clock

    @staticmethod
    def _key(profile: str) -> str:
        return f"cb:{profile}"

    async def state(self, profile: str) -> BreakerState:
        raw = await self.client.hgetall(self._key(profile))
        return BreakerState(
            status=raw.get("status", "closed"),
            failures=int(raw.get("failures", 0)),
            cooldown_s=float(raw.get("cooldown_s", 0)),
            open_until=float(raw.get("open_until", 0)),
        )

    async def effective_status(self, profile: str) -> Status:
        """What the next call would see: an open breaker whose cool-down is over is half open."""
        st = await self.state(profile)
        if st.status == "open" and self.clock() >= st.open_until:
            return "half_open"
        return st.status

    async def allow(self, profile: str) -> bool:
        st = await self.state(profile)
        if st.status == "closed":
            return True
        if st.status == "open" and self.clock() < st.open_until:
            return False
        # Cool-down over (or already half-open): exactly one caller wins the probe lease.
        won = await self.client.set(f"{self._key(profile)}:probe", "1", nx=True, ex=PROBE_LEASE_S)
        if won:
            await self.client.hset(self._key(profile), "status", "half_open")
            BREAKER_STATE.labels(profile).set(BREAKER_CODES["half_open"])
        return bool(won)

    async def record_success(self, profile: str) -> None:
        await self.client.delete(self._key(profile), f"{self._key(profile)}:probe")
        BREAKER_STATE.labels(profile).set(BREAKER_CODES["closed"])

    async def record_failure(self, profile: str) -> None:
        st = await self.state(profile)
        if st.status == "half_open":
            await self._open(profile, min(st.cooldown_s * 2, MAX_COOLDOWN_S))
            return
        failures = await self.client.hincrby(self._key(profile), "failures", 1)
        await self.client.expire(self._key(profile), KEY_TTL_S)
        if failures >= FAILURE_THRESHOLD and st.status == "closed":
            await self._open(profile, BASE_COOLDOWN_S)

    async def record_rate_limited(self, profile: str, reset_s: float) -> None:
        if reset_s > RATE_LIMIT_OPEN_THRESHOLD_S:
            await self.open_until(profile, self.clock() + reset_s)

    async def open_until(self, profile: str, ts: float) -> None:
        st = await self.state(profile)
        await self.client.hset(
            self._key(profile),
            mapping={
                "status": "open",
                "open_until": ts,
                "cooldown_s": st.cooldown_s or BASE_COOLDOWN_S,
                "failures": st.failures,
            },
        )
        await self.client.expire(self._key(profile), KEY_TTL_S)
        await self.client.delete(f"{self._key(profile)}:probe")
        BREAKER_STATE.labels(profile).set(BREAKER_CODES["open"])

    async def _open(self, profile: str, cooldown_s: float) -> None:
        await self.client.hset(
            self._key(profile),
            mapping={
                "status": "open",
                "cooldown_s": cooldown_s,
                "open_until": self.clock() + cooldown_s,
                "failures": 0,
            },
        )
        await self.client.expire(self._key(profile), KEY_TTL_S)
        await self.client.delete(f"{self._key(profile)}:probe")
        BREAKER_STATE.labels(profile).set(BREAKER_CODES["open"])
