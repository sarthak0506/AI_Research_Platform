"""Everything a node needs, built once per worker process."""

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.settings import Settings
from app.llm.client import LlmClient
from app.observability.events import RunEventStream
from app.prompts.registry import PromptRegistry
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
    fetch_concurrency: int = 4
    extras: dict[str, Any] = field(default_factory=dict)

    def limits(self, mode: str) -> RunLimits:
        return self.modes[mode]
