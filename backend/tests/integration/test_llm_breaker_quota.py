from datetime import UTC, datetime

import pytest
from app.llm.aliases import AliasConfig, LlmConfig, ModelProfile
from app.llm.breaker import CircuitBreaker
from app.llm.quota import DAY_TTL_S, QuotaDecision, QuotaManager
from valkey.asyncio import Valkey

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


START = datetime(2026, 12, 15, 10, 0, 5, tzinfo=UTC).timestamp()


def _config(prefix: str) -> LlmConfig:
    return LlmConfig(
        version=3,
        models={
            f"{prefix}large": ModelProfile(
                name=f"{prefix}large",
                id="groq/x",
                quota={"rpm": 10, "rpd": 100, "tpm": 8000, "tpd": 200000},
            ),
            f"{prefix}mod": ModelProfile(
                name=f"{prefix}mod", id="groq/m", quota={"rpd": 100, "tpm": 2000}
            ),
        },
        aliases={"a": AliasConfig(name="a", primary=f"{prefix}large")},
    )


# --- circuit breaker -------------------------------------------------------------------------


async def test_opens_on_fifth_consecutive_failure(valkey: Valkey, unique: str) -> None:
    cb = CircuitBreaker(valkey, Clock(START))
    for _ in range(4):
        await cb.record_failure(unique)
    assert (await cb.state(unique)).status == "closed"
    await cb.record_failure(unique)
    assert (await cb.state(unique)).status == "open"
    assert not await cb.allow(unique)


async def test_success_resets_count(valkey: Valkey, unique: str) -> None:
    cb = CircuitBreaker(valkey, Clock(START))
    for _ in range(4):
        await cb.record_failure(unique)
    await cb.record_success(unique)
    await cb.record_failure(unique)
    assert (await cb.state(unique)).failures == 1


async def test_429_reset_61s_opens_but_60s_does_not(valkey: Valkey, unique: str) -> None:
    cb = CircuitBreaker(valkey, Clock(START))
    await cb.record_rate_limited(unique, 60)
    assert await cb.allow(unique)
    await cb.record_rate_limited(unique, 61)
    assert not await cb.allow(unique)


async def test_cooldown_doubles_and_caps(valkey: Valkey, unique: str) -> None:
    clock = Clock(START)
    cb = CircuitBreaker(valkey, clock)
    for _ in range(5):
        await cb.record_failure(unique)
    cooldowns = []
    for _ in range(6):
        st = await cb.state(unique)
        cooldowns.append(st.cooldown_s)
        clock.now = st.open_until + 0.1
        assert await cb.allow(unique)  # the half-open probe
        await cb.record_failure(unique)  # probe fails: re-open, doubled
    assert cooldowns == [60, 120, 240, 480, 900, 900]


async def test_effective_status_sees_an_expired_open_as_half_open(
    valkey: Valkey, unique: str
) -> None:
    """What the metrics sampler reports: open until the cool-down ends, then half open."""
    clock = Clock(START)
    cb = CircuitBreaker(valkey, clock)
    assert await cb.effective_status(unique) == "closed"
    await cb.open_until(unique, START + 120)
    assert await cb.effective_status(unique) == "open"
    clock.now = START + 121
    assert await cb.effective_status(unique) == "half_open"
    assert (await cb.state(unique)).status == "open"  # reading never changes the breaker
    await cb.record_success(unique)
    assert await cb.effective_status(unique) == "closed"


async def test_half_open_single_probe_shared_between_instances(valkey: Valkey, unique: str) -> None:
    clock = Clock(START)
    a, b = CircuitBreaker(valkey, clock), CircuitBreaker(valkey, clock)
    for _ in range(5):
        await a.record_failure(unique)
    clock.now += 61
    assert await a.allow(unique)
    assert not await b.allow(unique)  # second process waits for the probe result
    await a.record_success(unique)
    assert await b.allow(unique)
    assert (await b.state(unique)).status == "closed"


# --- quota -----------------------------------------------------------------------------------


async def test_rpd_exhausted_on_101st_request(valkey: Valkey, unique: str) -> None:
    clock = Clock(START)
    quota = QuotaManager(valkey, _config(unique), clock)
    profile = f"{unique}large"
    for i in range(100):
        clock.now = START + i * 61  # new minute each time: only the daily limit applies
        assert (await quota.check(profile, 10)).kind == "allow"
        await quota.record(profile, 5, 5)
    decision = await quota.check(profile, 10)
    assert (decision.kind, decision.reason) == ("exhausted", "rpd")
    assert decision.reset_at == datetime(2026, 12, 16, tzinfo=UTC).timestamp()


async def test_tpd_exhausted(valkey: Valkey, unique: str) -> None:
    quota = QuotaManager(valkey, _config(unique), Clock(START))
    profile = f"{unique}large"
    await quota.record(profile, 150_000, 49_000)
    decision = await quota.check(profile, 2_000)
    assert (decision.kind, decision.reason) == ("exhausted", "tpd")


async def test_tpm_short_wait_vs_fallback(valkey: Valkey, unique: str) -> None:
    clock = Clock(START)  # 5 s into the minute
    quota = QuotaManager(valkey, _config(unique), clock)
    profile = f"{unique}large"
    await quota.record(profile, 7_000, 500)
    early = await quota.check(profile, 1_000)
    assert (early.kind, early.reason) == ("wait", "tpm")
    assert early.wait_s == pytest.approx(55)
    assert early.should_wait  # within a minute: waiting beats a worse or unavailable fallback
    clock.now = START + 45  # 50 s into the minute
    late = await quota.check(profile, 1_000)
    assert late.should_wait
    assert late.wait_s == pytest.approx(10)
    # a provider-reported reset beyond a minute: the client falls back instead of waiting
    assert not QuotaDecision("wait", wait_s=61).should_wait


async def test_counter_ttl_48h(valkey: Valkey, unique: str) -> None:
    quota = QuotaManager(valkey, _config(unique), Clock(START))
    await quota.record(f"{unique}large", 1, 1)
    ttl = await valkey.ttl(f"quota:model:{unique}large:20261215")
    assert 0 < ttl <= DAY_TTL_S


async def test_profile_without_rpm_never_waits_on_rpm(valkey: Valkey, unique: str) -> None:
    quota = QuotaManager(valkey, _config(unique), Clock(START))
    for _ in range(30):
        await quota.record(f"{unique}mod", 10, 10)
    assert (await quota.check(f"{unique}mod", 10)).kind == "allow"


async def test_reported_daily_exhaustion_wins_over_local_counts(
    valkey: Valkey, unique: str
) -> None:
    clock = Clock(START)
    quota = QuotaManager(valkey, _config(unique), clock)
    profile = f"{unique}large"
    await quota.apply_headers(
        profile,
        {
            "x-ratelimit-remaining-requests": "0",
            "x-ratelimit-reset-requests": "14m24s",
            "x-ratelimit-remaining-tokens": "7912",
            "x-ratelimit-reset-tokens": "659ms",
        },
    )
    decision = await quota.check(profile, 10)
    assert (decision.kind, decision.reason) == ("exhausted", "rpd_reported")
    assert decision.reset_at == pytest.approx(START + 864)
    clock.now = START + 865  # after the reported reset the header state no longer applies
    assert (await quota.check(profile, 10)).kind == "allow"


async def test_reported_tokens_short_wait(valkey: Valkey, unique: str) -> None:
    clock = Clock(START)
    quota = QuotaManager(valkey, _config(unique), clock)
    profile = f"{unique}large"
    await quota.apply_headers(
        profile,
        {
            "x-ratelimit-remaining-requests": "50",
            "x-ratelimit-reset-requests": "1h",
            "x-ratelimit-remaining-tokens": "100",
            "x-ratelimit-reset-tokens": "7.66s",
        },
    )
    decision = await quota.check(profile, 500)
    assert (decision.kind, decision.reason) == ("wait", "tpm_reported")
    assert decision.should_wait
    assert decision.wait_s == pytest.approx(7.66)
    assert (await quota.check(profile, 50)).kind == "allow"


async def test_responses_without_headers_change_nothing(valkey: Valkey, unique: str) -> None:
    quota = QuotaManager(valkey, _config(unique), Clock(START))
    await quota.apply_headers(f"{unique}large", {"content-type": "application/json"})
    assert not await valkey.exists(f"quota:model:{unique}large:hdr")
