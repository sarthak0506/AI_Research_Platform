"""Semantic cache against real Postgres (pgvector) and Valkey (spec §14.4, plan T7.4/T7.5).

The embedder is a stand-in: it maps a text to a vector chosen by the test, so each test sets the
similarity it needs exactly. Entities come from the guard fake ("in <Place>", four-digit years).
"""

import math
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
import pytest_asyncio
from app.cache.keys import load_cache_config
from app.cache.semantic_cache import CacheVersions, SemanticCache, l1_key
from app.core.settings import Settings
from app.db.models import CacheLookup, Report, ResearchRun, SemanticCacheEntry, User
from app.db.session import make_engine, make_session_factory
from app.tools.ml_client import MlServiceClient
from sqlalchemy import delete, select, update
from valkey.asyncio import Valkey

from tests.guard_fakes import FakeMl

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

CONFIG = next(
    p / "cache.yaml"
    for p in (Path("/app/config"), Path(__file__).resolve().parents[3] / "config")
    if (p / "cache.yaml").exists()
)
V1 = CacheVersions("1", "bundle-a", "models-a", "BAAI/bge-small-en-v1.5")
INDIA = "Impact of generative AI on employment in India"


def _unit(angle: float) -> list[float]:
    """A 384-d unit vector at ``angle`` from the first axis: cos(angle) is the similarity."""
    v = [0.0] * 384
    v[0], v[1] = math.cos(angle), math.sin(angle)
    return v


class Embedder(FakeMl):
    def __init__(self, vectors: dict[str, list[float]] | None = None) -> None:
        super().__init__()
        self.vectors = vectors or {}
        self.embedded: list[str] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.embedded += texts
        return [self.vectors.get(t, _unit(0.0)) for t in texts]


@pytest_asyncio.fixture
async def env(valkey: Valkey, unique: str) -> AsyncIterator[dict[str, Any]]:
    settings = Settings()
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    users = []
    async with sessions() as session:
        for n in range(2):
            user = User(email=f"{unique}-{n}@cache.test", password_hash="x", role="user")
            session.add(user)
            users.append(user)
        await session.commit()
    ml = Embedder()
    cache = SemanticCache(
        sessions, valkey, cast(MlServiceClient, ml), settings, load_cache_config(CONFIG)
    )
    yield {"sessions": sessions, "users": users, "ml": ml, "cache": cache, "valkey": valkey}
    for user in users:
        await cache.forget_user(user.id)
    async with sessions() as session:
        await session.execute(delete(User).where(User.id.in_([u.id for u in users])))
        await session.commit()
    await engine.dispose()


async def _report(
    env: dict[str, Any], user: User, mode: str = "quick"
) -> tuple[uuid.UUID, uuid.UUID]:
    run_id, report_id = uuid.uuid4(), uuid.uuid4()
    async with env["sessions"]() as session:
        session.add(
            ResearchRun(
                id=run_id,
                user_id=user.id,
                topic_masked=INDIA,
                topic_hash="t",
                mode=mode,
                started_at=datetime.now(UTC),
            )
        )
        await session.flush()
        session.add(
            Report(
                id=report_id,
                run_id=run_id,
                user_id=user.id,
                title="t",
                structured={},
                markdown="# t\n",
            )
        )
        await session.commit()
    return run_id, report_id


async def _store(
    env: dict[str, Any], user: User, query: str = INDIA, mode: str = "quick"
) -> uuid.UUID:
    run_id, report_id = await _report(env, user, mode)
    await env["cache"].store(
        run_id=run_id,
        user_id=user.id,
        report_id=report_id,
        query=query,
        mode=mode,
        versions=V1,
        quality=82.0,
    )
    return report_id


async def _lookup(
    env: dict[str, Any], user: User, query: str, mode: str = "quick", versions: CacheVersions = V1
) -> Any:
    return await env["cache"].lookup(
        user_id=user.id, run_id=None, query=query, mode=mode, versions=versions
    )


async def test_paraphrase_same_user_hits(env: dict[str, Any]) -> None:
    owner = env["users"][0]
    report_id = await _store(env, owner)
    paraphrase = "How is generative AI changing employment in India?"
    env["ml"].vectors["how is generative ai changing employment in india"] = _unit(math.acos(0.95))
    decision = await _lookup(env, owner, paraphrase)
    assert (decision.decision, decision.reason) == ("hit", "similar")
    assert decision.report_id == report_id
    assert decision.similarity == pytest.approx(0.95, abs=1e-3)
    async with env["sessions"]() as session:
        entry = await session.scalar(
            select(SemanticCacheEntry).where(SemanticCacheEntry.report_id == report_id)
        )
        lookups = (
            await session.scalars(select(CacheLookup).where(CacheLookup.user_id == owner.id))
        ).all()
    assert entry is not None
    assert entry.hit_count == 1
    assert [lk.decision for lk in lookups] == ["hit"]  # every lookup is recorded


async def test_india_vs_us_misses_on_entity_guard(env: dict[str, Any]) -> None:
    owner = env["users"][0]
    await _store(env, owner)
    # the stand-in embedder makes both queries identical: only the entity guard tells them apart
    decision = await _lookup(env, owner, "Impact of generative AI on employment in the US")
    assert (decision.decision, decision.reason) == ("miss", "entity_guard")
    assert decision.similarity == pytest.approx(1.0)
    year = await _lookup(env, owner, f"{INDIA} 2020")
    assert year.decision == "miss"


async def test_other_user_misses(env: dict[str, Any]) -> None:
    owner, other = env["users"]
    await _store(env, owner)
    decision = await _lookup(env, other, INDIA)  # same text: L1 key and SQL are per user
    assert (decision.decision, decision.reason) == ("miss", "no_candidate")


async def test_prompt_bundle_change_misses(env: dict[str, Any]) -> None:
    owner = env["users"][0]
    await _store(env, owner)
    for changed in (
        CacheVersions("1", "bundle-b", "models-a", V1.embedding_model),
        CacheVersions("2", "bundle-a", "models-a", V1.embedding_model),
        CacheVersions("1", "bundle-a", "models-b", V1.embedding_model),
    ):
        assert (await _lookup(env, owner, INDIA, versions=changed)).decision == "miss"


async def test_deep_entry_serves_quick_not_reverse(env: dict[str, Any]) -> None:
    owner, other = env["users"]
    await _store(env, owner, mode="deep")
    assert (await _lookup(env, owner, INDIA, mode="quick")).decision == "hit"
    await _store(env, other, mode="quick")
    assert (await _lookup(env, other, INDIA, mode="deep")).decision == "miss"


async def test_expired_or_invalidated_entry_misses(env: dict[str, Any]) -> None:
    owner, other = env["users"]
    await _store(env, owner)
    async with env["sessions"]() as session:
        await session.execute(
            update(SemanticCacheEntry)
            .where(SemanticCacheEntry.owner_user_id == owner.id)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await session.commit()
    assert (await _lookup(env, owner, INDIA)).decision == "miss"  # L1 key alone is not trusted
    await _store(env, other)
    assert await env["cache"].invalidate(reason="test", user_id=other.id) == 1
    assert (await _lookup(env, other, INDIA)).decision == "miss"


async def test_admin_invalidate_by_version(env: dict[str, Any]) -> None:
    owner = env["users"][0]
    await _store(env, owner)
    current = CacheVersions("1", "bundle-b", "models-a", V1.embedding_model)
    assert await env["cache"].invalidate(reason="version", current_versions=current) >= 1
    assert (await _lookup(env, owner, INDIA)).decision == "miss"


async def test_near_miss_logged_at_0_86(env: dict[str, Any]) -> None:
    owner = env["users"][0]
    await _store(env, owner)
    query = "Generative AI and jobs in India"
    env["ml"].vectors["generative ai and jobs in india"] = _unit(math.acos(0.86))
    decision = await _lookup(env, owner, query)
    assert (decision.decision, decision.reason) == ("near_miss", "below_threshold")
    assert decision.similarity == pytest.approx(0.86, abs=1e-3)


async def test_l1_exact_repeat_hits(env: dict[str, Any]) -> None:
    owner = env["users"][0]
    report_id = await _store(env, owner)
    embedded = len(env["ml"].embedded)
    decision = await _lookup(env, owner, "  impact of GENERATIVE AI on employment in India!  ")
    assert (decision.decision, decision.reason, decision.report_id) == (
        "hit",
        "exact_repeat",
        report_id,
    )
    assert len(env["ml"].embedded) == embedded  # no embedding needed


async def test_withdrawn_report_is_not_served(env: dict[str, Any]) -> None:
    owner = env["users"][0]
    report_id = await _store(env, owner)
    async with env["sessions"]() as session:
        await session.execute(
            update(Report).where(Report.id == report_id).values(deleted_at=datetime.now(UTC))
        )
        await session.commit()
    assert (await _lookup(env, owner, INDIA)).decision == "miss"


async def test_forget_user_removes_entries_and_l1_keys(env: dict[str, Any]) -> None:
    owner = env["users"][0]
    await _store(env, owner)
    assert await env["valkey"].get(l1_key(owner.id, "quick", V1, _hash(INDIA)))
    assert await env["cache"].forget_user(owner.id) == 1
    assert await env["valkey"].get(l1_key(owner.id, "quick", V1, _hash(INDIA))) is None
    assert (await _lookup(env, owner, INDIA)).decision == "miss"


def _hash(query: str) -> str:
    from app.cache.keys import normalize_query, query_hash

    return query_hash(normalize_query(query))
