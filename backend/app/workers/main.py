"""Research worker process: ``python -m app.workers.main`` (Compose service ``worker``)."""

import asyncio
import os
import signal
import socket
from pathlib import Path

import httpx
import structlog

from app.core.logging import configure_logging
from app.core.settings import Settings, get_settings
from app.core.valkey import make_valkey
from app.db.session import make_engine, make_session_factory
from app.llm.factory import build_llm_client
from app.llm.usage import UsageRecorder
from app.observability.events import RunEventStream
from app.prompts.registry import PromptRegistry
from app.research.credibility import load_credibility
from app.tools.fetch import FetchConfig, SafeFetcher
from app.tools.ml_client import MlServiceClient
from app.tools.search import PROVIDER_NAMES, build_providers
from app.workers.queue import JobQueue
from app.workers.research_worker import Worker
from app.workflows.config import load_modes
from app.workflows.deps import GraphDeps
from app.workflows.graph import build_graph, open_checkpointer
from app.workflows.runner import ResearchJobHandler

log = structlog.get_logger(__name__)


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


async def run() -> None:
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
    enabled = [n for n in settings.search_providers if n in PROVIDER_NAMES]
    if unknown := [n for n in settings.search_providers if n not in PROVIDER_NAMES]:
        log.warning("search_providers_unknown", skipped=unknown)
    async with (
        httpx.AsyncClient(base_url=settings.GATEWAY_BASE_URL) as gateway_http,
        httpx.AsyncClient(timeout=20.0, follow_redirects=False) as search_http,
        httpx.AsyncClient() as ml_http,
        open_checkpointer(settings) as checkpointer,
    ):
        deps = GraphDeps(
            settings=settings,
            sessions=sessions,
            llm=build_llm_client(settings, valkey, gateway_http, recorder=UsageRecorder(sessions)),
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
            ml=MlServiceClient(settings.ML_SERVICE_URL, ml_http),
            events=RunEventStream(valkey),
            credibility=load_credibility(Path(settings.CREDIBILITY_PATH)),
            modes=load_modes(settings.RESEARCH_MODES_PATH),
        )
        graph = build_graph(deps, checkpointer)
        consumer = f"{socket.gethostname()}-{os.getpid()}"
        queue = JobQueue.from_settings(valkey, settings, consumer=consumer)
        handler = ResearchJobHandler(deps, graph, settings.JOB_MAX_DELIVERIES)
        worker = Worker(queue, handler, heartbeat_s=settings.JOB_HEARTBEAT_SECONDS)
        Path("/tmp/worker-ready").touch()  # noqa: S108 - container-local healthcheck marker
        log.info("worker_started", consumer=consumer, providers=enabled)
        await worker.run_forever(stop)
    await valkey.aclose()
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
