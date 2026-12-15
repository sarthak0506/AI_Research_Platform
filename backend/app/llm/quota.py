"""Free-tier quota tracking per model profile (spec §15.3, §14.2).

Daily counters live in hash ``quota:model:{profile}:{YYYYMMDD}`` (UTC day, TTL 48 h); per-minute
counters in ``quota:model:{profile}:m:{epoch_minute}`` (TTL 120 s). ``check`` answers
``allow``, ``wait`` (per-minute limit; the client waits only if ``wait_s <= MAX_WAIT_S``, otherwise
it falls back) or ``exhausted`` (daily limit; the breaker stays open until ``reset_at``).
Limits are whatever ``.env`` QUOTA_* says — copy your real Groq limits there.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from app.llm.aliases import LlmConfig

MAX_WAIT_S = 20.0
DAY_TTL_S = 48 * 3600
MINUTE_TTL_S = 120


@dataclass(frozen=True)
class QuotaDecision:
    kind: Literal["allow", "wait", "exhausted"]
    wait_s: float = 0.0
    reset_at: float | None = None
    reason: str = ""

    @property
    def should_wait(self) -> bool:
        return self.kind == "wait" and self.wait_s <= MAX_WAIT_S


class QuotaManager:
    def __init__(self, client: Any, config: LlmConfig, clock: Callable[[], float] = time.time):
        self.client = client
        self.config = config
        self.clock = clock

    def _keys(self, profile: str, now: float) -> tuple[str, str]:
        day = datetime.fromtimestamp(now, UTC).strftime("%Y%m%d")
        return f"quota:model:{profile}:{day}", f"quota:model:{profile}:m:{int(now // 60)}"

    async def check(self, profile: str, est_tokens: int) -> QuotaDecision:
        limits = self.config.models[profile].quota
        if not limits:
            return QuotaDecision("allow")  # local models: no provider quota
        now = self.clock()
        day_key, minute_key = self._keys(profile, now)
        day = await self.client.hgetall(day_key)
        minute = await self.client.hgetall(minute_key)
        day_req, day_tok = int(day.get("req", 0)), int(day.get("tok", 0))
        min_req, min_tok = int(minute.get("req", 0)), int(minute.get("tok", 0))
        if "rpd" in limits and day_req + 1 > limits["rpd"]:
            return QuotaDecision("exhausted", reset_at=_next_utc_midnight(now), reason="rpd")
        if "tpd" in limits and day_tok + est_tokens > limits["tpd"]:
            return QuotaDecision("exhausted", reset_at=_next_utc_midnight(now), reason="tpd")
        wait_s = (int(now // 60) + 1) * 60 - now
        if "rpm" in limits and min_req + 1 > limits["rpm"]:
            return QuotaDecision("wait", wait_s=wait_s, reason="rpm")
        if "tpm" in limits and min_tok + est_tokens > limits["tpm"]:
            return QuotaDecision("wait", wait_s=wait_s, reason="tpm")
        return QuotaDecision("allow")

    async def record(self, profile: str, input_tokens: int, output_tokens: int) -> None:
        day_key, minute_key = self._keys(profile, self.clock())
        total = input_tokens + output_tokens
        pipe = self.client.pipeline(transaction=True)
        pipe.hincrby(day_key, "req", 1)
        pipe.hincrby(day_key, "tok", total)
        pipe.expire(day_key, DAY_TTL_S)
        pipe.hincrby(minute_key, "req", 1)
        pipe.hincrby(minute_key, "tok", total)
        pipe.expire(minute_key, MINUTE_TTL_S)
        await pipe.execute()


def _next_utc_midnight(now: float) -> float:
    today = datetime.fromtimestamp(now, UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return (today + timedelta(days=1)).timestamp()
