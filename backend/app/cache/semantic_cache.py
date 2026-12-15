"""Semantic cache lookup and store (spec §14.4).

Lookup order: an exact repeat (L1, Valkey) -> the owner's entries by vector similarity, filtered
in SQL by owner, expiry, invalidation, the four version keys and mode (an entry serves its own
mode and lighter ones: deep >= standard >= quick) -> similarity >= ``CACHE_HIT_THRESHOLD`` ->
the entity guard (same places, groups, organisations and dates). Every lookup is recorded in
``cache_lookups``. Only reports that passed the reuse rule (``reports.cache_eligible``) are stored.
"""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cache.keys import (
    MODE_RANK,
    CacheConfig,
    EntitySignature,
    classify_freshness,
    normalize_query,
    query_hash,
    signatures_match,
)
from app.core.settings import Settings
from app.db.models import CacheLookup, Report, SemanticCacheEntry
from app.tools.ml_client import MlServiceClient
from app.workflows.state import stable_id

Decision = Literal["hit", "miss", "near_miss", "disabled"]


@dataclass(frozen=True)
class CacheVersions:
    pipeline_version: str
    prompt_bundle_version: str
    model_config_hash: str
    embedding_model: str

    def key(self) -> str:
        joined = "|".join(
            (
                self.pipeline_version,
                self.prompt_bundle_version,
                self.model_config_hash,
                self.embedding_model,
            )
        )
        return hashlib.sha256(joined.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class CacheDecision:
    decision: Decision
    reason: str
    entry_id: uuid.UUID | None = None
    report_id: uuid.UUID | None = None
    similarity: float | None = None


def run_versions(run: Any, settings: Settings) -> CacheVersions:
    """The version keys of a run (set when it was created) plus the embedding model."""
    return CacheVersions(
        run.pipeline_version or "",
        run.prompt_bundle_version or "",
        run.model_config_hash or "",
        settings.EMBEDDING_MODEL,
    )


def l1_key(user_id: uuid.UUID, mode: str, versions: CacheVersions, qhash: str) -> str:
    return f"cache:l1:{user_id}:{mode}:{versions.key()}:{qhash}"


class SemanticCache:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        valkey: Any,
        ml: MlServiceClient,
        settings: Settings,
        cfg: CacheConfig,
    ) -> None:
        self.sessions = sessions
        self.valkey = valkey
        self.ml = ml
        self.settings = settings
        self.cfg = cfg

    def _ttl(self, freshness: str) -> timedelta:
        days = {
            "volatile": self.settings.CACHE_TTL_VOLATILE_DAYS,
            "slow": self.settings.CACHE_TTL_SLOW_DAYS,
            "static": self.settings.CACHE_TTL_STATIC_DAYS,
        }[freshness]
        return timedelta(days=days)

    def _usable(self, user_id: uuid.UUID, mode: str, versions: CacheVersions, now: datetime) -> Any:
        """Entries this lookup may serve, with a final, undeleted report (SQL filters)."""
        return (
            select(SemanticCacheEntry)
            .join(Report, Report.id == SemanticCacheEntry.report_id)
            .where(
                SemanticCacheEntry.owner_user_id == user_id,
                SemanticCacheEntry.scope == "private",
                SemanticCacheEntry.invalidated_at.is_(None),
                SemanticCacheEntry.expires_at > now,
                SemanticCacheEntry.pipeline_version == versions.pipeline_version,
                SemanticCacheEntry.prompt_bundle_version == versions.prompt_bundle_version,
                SemanticCacheEntry.model_config_hash == versions.model_config_hash,
                SemanticCacheEntry.embedding_model == versions.embedding_model,
                SemanticCacheEntry.mode_rank >= MODE_RANK[mode],
                Report.status == "final",
                Report.deleted_at.is_(None),
            )
        )

    async def lookup(
        self,
        *,
        user_id: uuid.UUID,
        run_id: uuid.UUID | None,
        query: str,
        mode: str,
        versions: CacheVersions,
    ) -> CacheDecision:
        decision = await self._decide(user_id, query, mode, versions)
        async with self.sessions() as session:
            session.add(
                CacheLookup(
                    run_id=run_id,
                    user_id=user_id,
                    top_entry_id=decision.entry_id,
                    top_similarity=decision.similarity,
                    decision=decision.decision,
                    reason=decision.reason,
                )
            )
            if decision.decision == "hit":
                await session.execute(
                    update(SemanticCacheEntry)
                    .where(SemanticCacheEntry.id == decision.entry_id)
                    .values(
                        hit_count=SemanticCacheEntry.hit_count + 1,
                        last_hit_at=datetime.now(UTC),
                    )
                )
            await session.commit()
        return decision

    async def _decide(
        self, user_id: uuid.UUID, query: str, mode: str, versions: CacheVersions
    ) -> CacheDecision:
        if not self.settings.CACHE_ENABLED:
            return CacheDecision("disabled", "cache_disabled")
        now = datetime.now(UTC)
        normalized = normalize_query(query)
        usable = self._usable(user_id, mode, versions, now)
        cached = await self.valkey.get(l1_key(user_id, mode, versions, query_hash(normalized)))
        if cached:
            async with self.sessions() as session:
                entry = await session.scalar(
                    usable.where(SemanticCacheEntry.id == uuid.UUID(str(cached)))
                )
            if entry is not None:
                return CacheDecision("hit", "exact_repeat", entry.id, entry.report_id, 1.0)
        [vector] = await self.ml.embed([normalized])
        distance = SemanticCacheEntry.query_embedding.cosine_distance(vector)
        async with self.sessions() as session:
            rows = (
                await session.execute(
                    usable.add_columns((1 - distance).label("similarity"))
                    .order_by(distance)
                    .limit(self.cfg.top_k)
                )
            ).all()
        if not rows:
            return CacheDecision("miss", "no_candidate")
        top_entry, top_sim = rows[0][0], float(rows[0][1])
        threshold = self.settings.CACHE_HIT_THRESHOLD
        if top_sim < threshold:
            kind: Decision = "near_miss" if top_sim >= self.cfg.near_miss_threshold else "miss"
            return CacheDecision(kind, "below_threshold", top_entry.id, None, round(top_sim, 4))
        [entities] = await self.ml.entities([query])
        signature = EntitySignature.from_entities(entities, query)
        for entry, sim in rows:
            if float(sim) < threshold:
                break
            if signatures_match(signature, EntitySignature.from_json(entry.entity_signature)):
                return CacheDecision(
                    "hit", "similar", entry.id, entry.report_id, round(float(sim), 4)
                )
        return CacheDecision("miss", "entity_guard", top_entry.id, None, round(top_sim, 4))

    async def store(
        self,
        *,
        run_id: uuid.UUID,
        user_id: uuid.UUID,
        report_id: uuid.UUID,
        query: str,
        mode: str,
        versions: CacheVersions,
        quality: float,
    ) -> uuid.UUID:
        """Store an eligible report (private to its owner). Idempotent per run."""
        now = datetime.now(UTC)
        normalized = normalize_query(query)
        qhash = query_hash(normalized)
        [vector] = await self.ml.embed([normalized])
        [entities] = await self.ml.entities([query])
        freshness = classify_freshness(query, now, self.cfg)
        expires_at = now + self._ttl(freshness)
        entry_id = stable_id(run_id, "cache", 1)
        async with self.sessions() as session:
            await session.execute(
                insert(SemanticCacheEntry)
                .values(
                    id=entry_id,
                    owner_user_id=user_id,
                    scope="private",
                    normalized_query=normalized,
                    query_hash=qhash,
                    query_embedding=vector,
                    entity_signature=EntitySignature.from_entities(entities, query).to_json(),
                    mode=mode,
                    mode_rank=MODE_RANK[mode],
                    report_id=report_id,
                    run_id=run_id,
                    pipeline_version=versions.pipeline_version,
                    prompt_bundle_version=versions.prompt_bundle_version,
                    model_config_hash=versions.model_config_hash,
                    embedding_model=versions.embedding_model,
                    quality_score=quality,
                    freshness_class=freshness,
                    expires_at=expires_at,
                )
                .on_conflict_do_nothing()
            )
            await session.commit()
        seconds = int((expires_at - now).total_seconds())
        for lighter, rank in MODE_RANK.items():  # an entry also serves lighter modes
            if rank <= MODE_RANK[mode]:
                await self.valkey.set(
                    l1_key(user_id, lighter, versions, qhash), str(entry_id), ex=seconds
                )
        return entry_id

    async def forget_user(self, user_id: uuid.UUID) -> int:
        async with self.sessions() as session:
            return await forget_user(session, self.valkey, user_id)

    async def invalidate(
        self,
        *,
        reason: str,
        user_id: uuid.UUID | None = None,
        current_versions: CacheVersions | None = None,
    ) -> int:
        async with self.sessions() as session:
            return await invalidate(
                session, reason=reason, user_id=user_id, current_versions=current_versions
            )


async def forget_user(session: AsyncSession, valkey: Any, user_id: uuid.UUID) -> int:
    """Delete the user's entries and exact-repeat keys; returns entries deleted."""
    result = await session.execute(
        delete(SemanticCacheEntry).where(SemanticCacheEntry.owner_user_id == user_id)
    )
    await session.commit()
    async for key in valkey.scan_iter(match=f"cache:l1:{user_id}:*", count=200):
        await valkey.delete(key)
    return int(getattr(result, "rowcount", 0) or 0)


async def invalidate(
    session: AsyncSession,
    *,
    reason: str,
    user_id: uuid.UUID | None = None,
    current_versions: CacheVersions | None = None,
) -> int:
    """Mark entries invalid: all, one user's, and/or those not on ``current_versions``.
    An invalidated entry is never served; its exact-repeat key then finds nothing usable."""
    stmt = update(SemanticCacheEntry).where(SemanticCacheEntry.invalidated_at.is_(None))
    if user_id is not None:
        stmt = stmt.where(SemanticCacheEntry.owner_user_id == user_id)
    if current_versions is not None:
        v = current_versions
        stmt = stmt.where(
            (SemanticCacheEntry.pipeline_version != v.pipeline_version)
            | (SemanticCacheEntry.prompt_bundle_version != v.prompt_bundle_version)
            | (SemanticCacheEntry.model_config_hash != v.model_config_hash)
            | (SemanticCacheEntry.embedding_model != v.embedding_model)
        )
    result = await session.execute(
        stmt.values(invalidated_at=datetime.now(UTC), invalidated_reason=reason[:64])
    )
    await session.commit()
    return int(getattr(result, "rowcount", 0) or 0)
