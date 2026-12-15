"""Admin alias overrides read from ``llm_alias_overrides`` (plan T9.5).

The LLM client asks for them before each call; they are cached in the process for ``ttl_s``
seconds, so an admin change reaches the API and the worker within that time without a restart.
"""

import time
from collections.abc import Callable

import structlog
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import LlmAliasOverride
from app.llm.aliases import AliasOverride

log = structlog.get_logger(__name__)
DEFAULT_TTL_S = 10.0


def to_override(row: LlmAliasOverride) -> AliasOverride:
    return AliasOverride(primary=row.primary, fallbacks=row.fallbacks, enabled=row.enabled)


async def load_overrides(session: AsyncSession) -> dict[str, AliasOverride]:
    out: dict[str, AliasOverride] = {}
    for row in await session.scalars(select(LlmAliasOverride)):
        try:
            out[row.alias] = to_override(row)
        except ValidationError:
            log.warning("alias_override_invalid", alias=row.alias)
    return out


class DbOverrideSource:
    """Callable source of overrides for ``LlmClient`` (``override_source=``)."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        ttl_s: float = DEFAULT_TTL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.sessions, self.ttl_s, self.clock = sessions, ttl_s, clock
        self._cached: dict[str, AliasOverride] = {}
        self._loaded_at: float | None = None

    async def __call__(self) -> dict[str, AliasOverride]:
        now = self.clock()
        if self._loaded_at is None or now - self._loaded_at >= self.ttl_s:
            try:
                async with self.sessions() as session:
                    self._cached = await load_overrides(session)
            except Exception:  # keep the last good mapping if the DB blips
                log.warning("alias_overrides_unavailable", exc_info=True)
                if self._loaded_at is None:
                    self._cached = {}
            self._loaded_at = now
        return self._cached
