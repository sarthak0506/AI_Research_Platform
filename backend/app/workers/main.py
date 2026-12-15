"""Research worker process: ``python -m app.workers.main`` (Compose service ``worker``)."""

import asyncio
import contextlib
import os
import signal
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import structlog

from app.cache.keys import load_cache_config
from app.cache.semantic_cache import SemanticCache
from app.core.logging import configure_logging
from app.core.settings import Settings, get_settings
from app.core.valkey import make_valkey
from app.db.session import make_engine, make_session_factory
from app.evaluation.config import load_evaluation_config
from app.guardrails.providers import get_guardrail_provider
from app.llm.factory import build_llm_client
from app.llm.overrides import DbOverrideSource
from app.llm.usage import UsageRecorder
from app.observability import metric_hooks, metrics
from app.observability.events import RunEventStream
from app.observability.tracing import build_tracer
from app.prompts.registry import PromptRegistry
from app.research.credibility import load_credibility
from app.tools.fetch import FetchConfig, SafeFetcher
from app.tools.ml_client import MlServiceClient
from app.tools.search import PROVIDER_NAMES, build_providers
from app.workers.queue import JobQueue
from app.workers.research_worker import Worker
from app.workflows.config import load_modes
from app.workflows.control import expire_awaiting_runs
from app.workflows.deps import GraphDeps
from app.workflows.graph import build_graph, open_checkpointer
from app.workflows.runner import ResearchJobHandler

log = structlog.get_logger(__name__)
METRICS_SAMPLE_S = 15
EXPIRE_SWEEP_S = 600


def fetch_config(settings: Settings) -> FetchConfig:
    return FetchConfig(
        max_bytes=settings.FETCH_MAX_BYTES,
        max_redirects=settings.FETCH_MAX_REDIRECTS,
        connect_timeout_s=settings.FETCH_CONNECT_TIMEOUT_S,
        read_timeout_s=settings.FETCH_READ_TIMEOUT_S,
        per_domain_delay_s=settings.FETCH_PER_DOMAIN_DELAY_S,
        user_agent=settings.FETCH_USER_AGENT,
        respect_robots=settings.FETCH_RESPECT_ROBOTS,
        cache_ttl_s=settings.FETCH_CACHE_TTL_HOURS * 3600,
    )


async def run(customize: Callable[[GraphDeps], GraphDeps] | None = None) -> None:
    """Run until SIGTERM. ``customize`` lets a test entry point swap search and fetch."""
    settings = get_settings()
    settings.require("GATEWAY_API_KEY", "VALKEY_PASSWORD", "POSTGRES_APP_PASSWORD")
    configure_logging(settings.LOG_LEVEL, settings.LOG_FORMAT)
    valkey = make_valkey(settings)
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    metric_hooks.install()
    metrics.serve(settings.METRICS_PORT)
    tracer = build_tracer(settings)
    log.info("tracing", enabled=tracer.enabled, masked=tracer.mask)
    enabled = [n for n in settings.search_providers if n in PROVIDER_NAMES]
    if unknown := [n for n in settings.search_providers if n not in PROVIDER_NAMES]:
        log.warning("search_providers_unknown", skipped=unknown)
    async with (
        httpx.AsyncClient(base_url=settings.GATEWAY_BASE_URL) as gateway_http,
        httpx.AsyncClient(timeout=20.0, follow_redirects=False) as search_http,
        httpx.AsyncClient() as ml_http,
        open_checkpointer(settings) as checkpointer,
    ):
        ml = MlServiceClient(settings.ML_SERVICE_URL, ml_http)
        deps = GraphDeps(
            settings=settings,
            sessions=sessions,
            llm=build_llm_client(
                settings,
                valkey,
                gateway_http,
                recorder=UsageRecorder(sessions),
                override_source=DbOverrideSource(sessions),
                tracer=tracer,
            ),
            prompts=PromptRegistry(),
            providers=build_providers(
                enabled,
                search_http,
                searxng_url=settings.SEARXNG_URL,
                openalex_api_key=settings.OPENALEX_API_KEY.get_secret_value() or None,
                mailto=settings.CROSSREF_MAILTO or None,
                semantic_scholar_api_key=(
                    settings.SEMANTIC_SCHOLAR_API_KEY.get_secret_value() or None
                ),
            ),
            fetcher=SafeFetcher(fetch_config(settings), cache=valkey),
            ml=ml,
            guardrails=get_guardrail_provider(settings, ml),
            events=RunEventStream(valkey),
            credibility=load_credibility(Path(settings.CREDIBILITY_PATH)),
            modes=load_modes(settings.RESEARCH_MODES_PATH),
            evaluation=load_evaluation_config(settings.EVALUATION_CONFIG_PATH),
            cache=SemanticCache(
                sessions, valkey, ml, settings, load_cache_config(settings.CACHE_CONFIG_PATH)
            )
            if settings.CACHE_ENABLED
            else None,
            tracer=tracer,
        )
        if customize is not None:
            deps = customize(deps)
        graph = build_graph(deps, checkpointer)
        consumer = f"{socket.gethostname()}-{os.getpid()}"
        queue = JobQueue.from_settings(valkey, settings, consumer=consumer)
        handler = ResearchJobHandler(deps, graph, settings.JOB_MAX_DELIVERIES)
        worker = Worker(queue, handler, heartbeat_s=settings.JOB_HEARTBEAT_SECONDS)
        Path("/tmp/worker-ready").touch()  # noqa: S108 - container-local healthcheck marker
        log.info("worker_started", consumer=consumer, providers=enabled)
        sweeper = asyncio.create_task(_expire_awaiting(deps, stop))
        sampler = asyncio.create_task(_sample_metrics(deps, valkey, queue, stop))
        await worker.run_forever(stop)
        await sweeper
        await sampler
    await asyncio.to_thread(tracer.flush)  # send buffered spans before the process exits
    await valkey.aclose()
    await engine.dispose()


async def _sample_metrics(
    deps: GraphDeps, valkey: Any, queue: JobQueue, stop: asyncio.Event
) -> None:
    """Valkey memory, queue depth and breaker states for Prometheus (alerts: memory near max,
    DLQ not empty, breaker open)."""
    while not stop.is_set():
        try:
            await metrics.sample_valkey(
                valkey, queue, deps.llm.breaker, deps.llm.config.models.keys()
            )
        except Exception as exc:  # a Valkey blip must not stop the worker
            log.warning("metrics_sample_failed", error=type(exc).__name__)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=METRICS_SAMPLE_S)


async def _expire_awaiting(deps: GraphDeps, stop: asyncio.Event) -> None:
    """Every few minutes, cancel runs that waited for input longer than 7 days (spec §6.4)."""
    while not stop.is_set():
        try:
            if expired := await expire_awaiting_runs(deps.sessions, deps.events):
                log.info("awaiting_runs_expired", runs=expired)
        except Exception as exc:  # a database or Valkey blip must not stop the worker
            log.warning("expire_awaiting_failed", error=type(exc).__name__)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=EXPIRE_SWEEP_S)


if __name__ == "__main__":
    asyncio.run(run())
