"""DbOverrideSource: cached for ttl_s, keeps the last good mapping when the DB is unreachable."""

from contextlib import asynccontextmanager
from typing import Any

import pytest
from app.db.models import LlmAliasOverride
from app.llm.overrides import DbOverrideSource

pytestmark = pytest.mark.asyncio


class FakeSessions:
    def __init__(self) -> None:
        self.rows: list[LlmAliasOverride] = []
        self.loads = 0
        self.fail = False

    def __call__(self) -> Any:
        @asynccontextmanager
        async def session() -> Any:
            if self.fail:
                raise ConnectionError("db down")
            self.loads += 1
            outer = self

            class S:
                async def scalars(self, _q: Any) -> list[LlmAliasOverride]:
                    return list(outer.rows)

            yield S()

        return session()


async def test_cached_for_ttl_then_reloaded() -> None:
    now = [100.0]
    sessions = FakeSessions()
    source = DbOverrideSource(sessions, ttl_s=10, clock=lambda: now[0])  # type: ignore[arg-type]
    assert await source() == {}
    sessions.rows = [LlmAliasOverride(alias="planner", primary="small", enabled=True)]
    now[0] += 5
    assert await source() == {}  # still cached
    now[0] += 5
    got = await source()
    assert got["planner"].primary == "small"
    assert sessions.loads == 2


async def test_keeps_last_good_mapping_when_db_fails() -> None:
    now = [0.0]
    sessions = FakeSessions()
    sessions.rows = [LlmAliasOverride(alias="judge", enabled=False)]
    source = DbOverrideSource(sessions, ttl_s=1, clock=lambda: now[0])  # type: ignore[arg-type]
    assert not (await source())["judge"].enabled
    sessions.fail = True
    now[0] += 2
    assert not (await source())["judge"].enabled


async def test_empty_when_db_fails_before_first_load() -> None:
    sessions = FakeSessions()
    sessions.fail = True
    assert await DbOverrideSource(sessions, ttl_s=1)() == {}  # type: ignore[arg-type]
