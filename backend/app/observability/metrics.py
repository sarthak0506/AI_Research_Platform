"""Prometheus metrics (plan T9.1). Each process (api, worker) has its own registry and serves it on
a separate internal port (``METRICS_PORT``) that Compose never publishes, so ``/metrics`` is not
reachable through the API's public port or the UI proxy.

Labels are bounded sets only (mode, status, alias, model, provider, stage, action, decision,
reason, profile): never a run id, user id, topic or URL.
"""

from collections.abc import Iterable
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, start_http_server

REGISTRY = CollectorRegistry(auto_describe=True)

RESEARCH_RUNS_TOTAL = Counter(
    "research_runs_total",
    "Research runs that ended, by mode and final status",
    ["mode", "status"],
    registry=REGISTRY,
)
RUN_DURATION_SECONDS = Histogram(
    "research_run_duration_seconds",
    "Wall-clock time from start to end of a run",
    ["mode"],
    buckets=(10, 30, 60, 120, 300, 600, 1200, 2400, 3600),
    registry=REGISTRY,
)
LLM_TOKENS_TOTAL = Counter(
    "llm_tokens_total",
    "LLM tokens by alias, model and direction (input or output)",
    ["alias", "model", "direction"],
    registry=REGISTRY,
)
LLM_CALLS_TOTAL = Counter(
    "llm_calls_total",
    "LLM call attempts by alias, provider and outcome",
    ["alias", "provider", "status"],
    registry=REGISTRY,
)
LLM_LATENCY_SECONDS = Histogram(
    "llm_latency_seconds",
    "Latency of LLM call attempts",
    ["alias", "model", "provider"],
    buckets=(0.25, 0.5, 1, 2, 4, 8, 15, 30, 60, 120),
    registry=REGISTRY,
)
LLM_FALLBACK_TOTAL = Counter(
    "llm_fallback_total",
    "Completed LLM calls served by a fallback model",
    ["alias"],
    registry=REGISTRY,
)
GUARDRAIL_EVENTS_TOTAL = Counter(
    "guardrail_events_total",
    "Guardrail events by stage and action",
    ["stage", "action"],
    registry=REGISTRY,
)
CACHE_LOOKUPS_TOTAL = Counter(
    "cache_lookups_total",
    "Semantic cache lookups by decision and reason",
    ["decision", "reason"],
    registry=REGISTRY,
)
CACHE_SIMILARITY = Histogram(
    "cache_similarity",
    "Top cosine similarity found by a semantic cache lookup",
    buckets=(0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.93, 0.95, 0.97, 0.99, 1.0),
    registry=REGISTRY,
)
EVALUATION_OVERALL_SCORE = Histogram(
    "evaluation_overall_score",
    "Overall quality score of evaluated reports (0-100)",
    buckets=(10, 20, 30, 40, 50, 60, 70, 75, 80, 90, 100),
    registry=REGISTRY,
)
BREAKER_STATE = Gauge(
    "llm_breaker_state",
    "Circuit breaker per model profile: 0 closed, 1 half open, 2 open",
    ["profile"],
    registry=REGISTRY,
)
BREAKER_CODES = {"closed": 0, "half_open": 1, "open": 2}
RETRIEVED_CHUNKS_TOTAL = Counter(
    "retrieved_chunks_total",
    "Page chunks stored from fetched sources (denominator for the quarantine-rate alert)",
    registry=REGISTRY,
)
VALKEY_USED_MEMORY_BYTES = Gauge(
    "valkey_used_memory_bytes", "Valkey used_memory, sampled by the worker", registry=REGISTRY
)
VALKEY_MAXMEMORY_BYTES = Gauge(
    "valkey_maxmemory_bytes",
    "Valkey maxmemory (0: no limit), sampled by the worker",
    registry=REGISTRY,
)
JOB_QUEUE_PENDING = Gauge(
    "job_queue_pending", "Jobs delivered to a worker and not yet acknowledged", registry=REGISTRY
)
JOB_QUEUE_DLQ_LENGTH = Gauge(
    "job_queue_dlq_length", "Jobs in the dead-letter stream", registry=REGISTRY
)


async def sample_valkey(
    client: Any, queue: Any, breaker: Any = None, profiles: Iterable[str] = ()
) -> None:
    """Refresh the Valkey, job-queue and breaker gauges (the worker calls this every few seconds).
    Breaker states are read from Valkey, the shared truth: a gauge set only on transitions would
    stay "open" in a process that never saw the breaker close."""
    for profile in profiles if breaker is not None else ():
        BREAKER_STATE.labels(profile).set(BREAKER_CODES[await breaker.effective_status(profile)])
    memory = await client.info("memory")
    VALKEY_USED_MEMORY_BYTES.set(int(memory.get("used_memory", 0)))
    VALKEY_MAXMEMORY_BYTES.set(int(memory.get("maxmemory", 0)))
    JOB_QUEUE_PENDING.set(await queue.pending_count())
    JOB_QUEUE_DLQ_LENGTH.set(await client.xlen(queue.dlq))


def serve(port: int) -> None:
    """Serve this process's metrics on ``port`` (0 disables), in a daemon thread."""
    if port:
        start_http_server(port, addr="0.0.0.0", registry=REGISTRY)  # noqa: S104 - container-internal
