"""Prometheus metrics: bounded labels, row hooks, and no public /metrics route."""

import pytest
from app.db.models import CacheLookup, Evaluation, GuardrailEvent
from app.observability import metric_hooks, metrics

FORBIDDEN_LABELS = {"run_id", "user_id", "topic", "url", "email", "trace_id", "report_id", "query"}


def _value(name: str, labels: dict[str, str] | None = None) -> float:
    return metrics.REGISTRY.get_sample_value(name, labels or {}) or 0.0


def test_no_high_cardinality_labels() -> None:
    for metric in metrics.REGISTRY.collect():
        for sample in metric.samples:
            assert not FORBIDDEN_LABELS & set(sample.labels), metric.name
    collectors = [
        metrics.RESEARCH_RUNS_TOTAL,
        metrics.LLM_TOKENS_TOTAL,
        metrics.LLM_CALLS_TOTAL,
        metrics.LLM_LATENCY_SECONDS,
        metrics.LLM_FALLBACK_TOTAL,
        metrics.GUARDRAIL_EVENTS_TOTAL,
        metrics.CACHE_LOOKUPS_TOTAL,
        metrics.BREAKER_STATE,
        metrics.RUN_DURATION_SECONDS,
    ]
    for collector in collectors:
        assert not FORBIDDEN_LABELS & set(collector._labelnames)


def test_exposition_names_match_the_spec() -> None:
    names = {m.name for m in metrics.REGISTRY.collect()}
    # counters are exposed with a _total suffix; the family name drops it
    assert {"research_runs", "llm_tokens", "guardrail_events", "cache_lookups"} <= names


def test_cache_lookup_metric_labels() -> None:
    labels = {"decision": "near_miss", "reason": "below_threshold"}
    before = _value("cache_lookups_total", labels)
    bucket = {"le": "0.9"}
    similar_before = _value("cache_similarity_bucket", bucket)
    row = CacheLookup(decision="near_miss", reason="below_threshold", top_similarity=0.86)
    metric_hooks._cache_lookup(None, None, row)
    assert _value("cache_lookups_total", labels) == before + 1
    assert _value("cache_similarity_bucket", bucket) == similar_before + 1


def test_guardrail_and_evaluation_hooks() -> None:
    labels = {"stage": "output", "action": "block"}
    before = _value("guardrail_events_total", labels)
    metric_hooks._guardrail(None, None, GuardrailEvent(stage="output", action="block"))
    assert _value("guardrail_events_total", labels) == before + 1
    count = _value("evaluation_overall_score_count")
    metric_hooks._evaluation(None, None, Evaluation(overall_score=81.5))
    metric_hooks._evaluation(None, None, Evaluation(overall_score=None))
    assert _value("evaluation_overall_score_count") == count + 1


def test_hooks_install_once() -> None:
    metric_hooks.install()
    metric_hooks.install()
    from sqlalchemy import event

    assert event.contains(GuardrailEvent, "after_insert", metric_hooks._guardrail)


def test_api_has_no_public_metrics_route() -> None:
    from app.core.settings import Settings
    from app.main import create_app
    from pydantic import SecretStr

    secret = SecretStr("unit-test-only")
    settings = Settings(JWT_SECRET=secret, POSTGRES_APP_PASSWORD=secret, VALKEY_PASSWORD=secret)
    app = create_app(settings)
    assert "/metrics" not in {getattr(r, "path", "") for r in app.routes}


class _FakeValkey:
    def __init__(self, used: int, maxmemory: int, dlq: int) -> None:
        self.used, self.maxmemory, self.dlq = used, maxmemory, dlq

    async def info(self, section: str) -> dict[str, int]:
        assert section == "memory"
        return {"used_memory": self.used, "maxmemory": self.maxmemory}

    async def xlen(self, key: str) -> int:
        assert key.endswith(":dlq")
        return self.dlq


class _FakeQueue:
    dlq = "jobs:dlq"

    async def pending_count(self) -> int:
        return 3


class _FakeBreaker:
    def __init__(self, states: dict[str, str]) -> None:
        self.states = states

    async def effective_status(self, profile: str) -> str:
        return self.states[profile]


@pytest.mark.asyncio
async def test_sampler_sets_valkey_queue_and_breaker_gauges() -> None:
    metrics.BREAKER_STATE.labels("sampled-a").set(metrics.BREAKER_CODES["open"])  # stale value
    breaker = _FakeBreaker({"sampled-a": "closed", "sampled-b": "open"})
    await metrics.sample_valkey(
        _FakeValkey(900, 1000, 2), _FakeQueue(), breaker, ["sampled-a", "sampled-b"]
    )
    value = metrics.REGISTRY.get_sample_value
    assert value("valkey_used_memory_bytes") == 900
    assert value("valkey_maxmemory_bytes") == 1000
    assert value("job_queue_pending") == 3
    assert value("job_queue_dlq_length") == 2
    assert value("llm_breaker_state", {"profile": "sampled-a"}) == 0  # Valkey wins over stale
    assert value("llm_breaker_state", {"profile": "sampled-b"}) == 2
