"""Everything a node needs, built once per worker process."""

import asyncio
import weakref
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cache.semantic_cache import SemanticCache
from app.core.settings import Settings
from app.evaluation.config import EvaluationConfig
from app.guardrails import GuardrailProvider
from app.llm.client import LlmClient
from app.observability.events import RunEventStream
from app.observability.tracing import NOOP, Tracer
from app.prompts.registry import PromptRegistry
from app.research.credibility import CredibilityConfig
from app.tools.fetch import SafeFetcher
from app.tools.ml_client import MlServiceClient
from app.tools.search.base import SearchProvider
from app.workflows.config import RunLimits


@dataclass
class GraphDeps:
    settings: Settings
    sessions: async_sessionmaker[AsyncSession]
    llm: LlmClient
    prompts: PromptRegistry
    providers: list[SearchProvider]
    fetcher: SafeFetcher
    ml: MlServiceClient
    events: RunEventStream
    modes: dict[str, RunLimits]
    credibility: CredibilityConfig
    guardrails: GuardrailProvider
    evaluation: EvaluationConfig
    cache: SemanticCache | None = None  # None: no semantic cache (tests, CACHE_ENABLED=false)
    tracer: Tracer = NOOP  # Langfuse spans per node; the no-op tracer unless tracing is on
    fetch_concurrency: int = 4
    extras: dict[str, Any] = field(default_factory=dict)

    _fetch_sem: asyncio.Semaphore | None = None
    _url_locks: "weakref.WeakValueDictionary[str, asyncio.Lock]" = field(
        default_factory=weakref.WeakValueDictionary
    )

    def limits(self, mode: str) -> RunLimits:
        return self.modes[mode]

    def url_lock(self, canonical_url: str) -> asyncio.Lock:
        """Parallel branches that find the same page fetch it once (the second reuses the row)."""
        lock = self._url_locks.get(canonical_url)
        if lock is None:  # entries vanish once no branch holds the lock: no unbounded growth
            lock = self._url_locks[canonical_url] = asyncio.Lock()
        return lock

    def fetch_semaphore(self) -> asyncio.Semaphore:
        """Shared by all search branches of this worker: bounds concurrent page fetches."""
        if self._fetch_sem is None:
            self._fetch_sem = asyncio.Semaphore(self.fetch_concurrency)
        return self._fetch_sem
