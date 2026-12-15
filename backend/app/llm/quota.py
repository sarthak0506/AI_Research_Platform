"""Free-tier quota tracking per model profile (spec §15.3, §14.2).

Daily counters live in hash ``quota:model:{profile}:{YYYYMMDD}`` (UTC day, TTL 48 h); per-minute
counters in ``quota:model:{profile}:m:{epoch_minute}`` (TTL 120 s). ``check`` answers
``allow``, ``wait`` (per-minute limit; the client waits only if ``wait_s <= MAX_WAIT_S``, otherwise
it falls back) or ``exhausted`` (daily limit; the breaker stays open until ``reset_at``).
Limits are whatever ``.env`` QUOTA_* says — copy your real Groq limits there.
"""

import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from app.llm.aliases import LlmConfig

MAX_WAIT_S = 60.0
"""Longest wait for a per-minute limit before falling back. 20 s was too short live (2026-12-15):
parallel writer calls drained Groq's token bucket and its reset exceeded 20 s, while both
fallbacks were unavailable, so the run failed. A minute fits every mode's wall clock."""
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

    async def apply_headers(self, profile: str, headers: Mapping[str, str]) -> None:
        """Store the provider's own remaining counts (Groq ``x-ratelimit-*``, forwarded by Bifrost).

        They are authoritative over local counters because they include every client of the key.
        """
        now = self.clock()
        fields: dict[str, float] = {}
        for kind in ("requests", "tokens"):
            remaining = headers.get(f"x-ratelimit-remaining-{kind}")
            reset = headers.get(f"x-ratelimit-reset-{kind}")
            reset_s = parse_duration_s(reset) if reset else None
            if remaining is None or reset_s is None:
                continue
            try:
                fields[f"remaining_{kind}"] = float(remaining)
            except ValueError:
                continue
            fields[f"{kind}_reset_at"] = now + reset_s
        if not fields:
            return
        key = f"quota:model:{profile}:hdr"
        await self.client.hset(key, mapping=fields)
        await self.client.expire(key, DAY_TTL_S)

    async def check(self, profile: str, est_tokens: int) -> QuotaDecision:
        limits = self.config.models[profile].quota
        now = self.clock()
        reported = await self._from_headers(profile, est_tokens, now)
        if reported is not None:
            return reported
        if not limits:
            return QuotaDecision("allow")  # no configured quota for this profile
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

    async def _from_headers(
        self, profile: str, est_tokens: int, now: float
    ) -> QuotaDecision | None:
        hdr = await self.client.hgetall(f"quota:model:{profile}:hdr")
        if not hdr:
            return None
        req_reset = float(hdr.get("requests_reset_at", 0))
        if "remaining_requests" in hdr and now < req_reset and float(hdr["remaining_requests"]) < 1:
            return QuotaDecision("exhausted", reset_at=req_reset, reason="rpd_reported")
        tok_reset = float(hdr.get("tokens_reset_at", 0))
        if (
            "remaining_tokens" in hdr
            and now < tok_reset
            and float(hdr["remaining_tokens"]) < est_tokens
        ):
            return QuotaDecision("wait", wait_s=tok_reset - now, reason="tpm_reported")
        return None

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


_DURATION = re.compile(
    r"^(?:(?P<h>\d+(?:\.\d+)?)h)?(?:(?P<m>\d+(?:\.\d+)?)m(?!s))?"
    r"(?:(?P<s>\d+(?:\.\d+)?)s)?(?:(?P<ms>\d+(?:\.\d+)?)ms)?$"
)


def parse_duration_s(value: str) -> float | None:
    """Seconds from `retry-after` ("120") or Groq reset headers ("2m59.56s", "7.66s")."""
    value = value.strip()
    try:
        return float(value)
    except ValueError:
        pass
    match = _DURATION.match(value)
    if not match or not any(match.groupdict().values()):
        return None
    parts = {k: float(v) for k, v in match.groupdict().items() if v}
    return (
        parts.get("h", 0) * 3600
        + parts.get("m", 0) * 60
        + parts.get("s", 0)
        + parts.get("ms", 0) / 1000
    )
