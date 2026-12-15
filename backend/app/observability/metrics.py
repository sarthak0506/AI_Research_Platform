"""Prometheus metrics (plan T9.1). Each process (api, worker) has its own registry and serves it on
a separate internal port (``METRICS_PORT``) that Compose never publishes, so ``/metrics`` is not
reachable through the API's public port or the UI proxy.

Labels are bounded sets only (mode, status, alias, model, provider, stage, action, decision,
reason, profile): never a run id, user id, topic or URL.
"""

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


def serve(port: int) -> None:
    """Serve this process's metrics on ``port`` (0 disables), in a daemon thread."""
    if port:
        start_http_server(port, addr="0.0.0.0", registry=REGISTRY)  # noqa: S104 - container-internal
