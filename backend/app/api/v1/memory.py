"""/api/v1/memory and /api/v1/cache (spec §14): a user's recent queries, their cache figures and
"forget everything"; admins can invalidate cache entries."""

import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import (
    CurrentUser,
    SessionDep,
    SettingsDep,
    ValkeyDep,
    client_ip,
    require_roles,
)
from app.cache.recent import RecentQueries
from app.cache.semantic_cache import CacheVersions, forget_user, invalidate
from app.db.models import CacheLookup, SemanticCacheEntry, User
from app.llm.aliases import load_llm_config, model_config_hash
from app.prompts.registry import prompt_bundle_version
from app.services.admin import audit

router = APIRouter(tags=["memory"])
AdminUser = Annotated[User, Depends(require_roles("admin"))]
log = structlog.get_logger(__name__)
STATS_DAYS = 30


class RecentQueryOut(BaseModel):
    run_id: uuid.UUID
    topic: str
    mode: str
    at: datetime


class CacheStatsOut(BaseModel):
    entries: int  # usable now: not expired, not invalidated
    reports_served: int  # times one of the user's cached reports was served
    lookups: dict[str, int]  # decision -> count, last 30 days
    hit_rate: float | None  # hits / lookups, last 30 days
    days: int = STATS_DAYS


class ForgetOut(BaseModel):
    cache_entries: int
    recent_queries: int


class InvalidateIn(BaseModel):
    reason: str = Field(min_length=1, max_length=64)
    user_id: uuid.UUID | None = None
    stale_only: bool = False  # only entries made with other pipeline/prompt/model versions


class InvalidateOut(BaseModel):
    invalidated: int


@router.get("/memory/recent-queries", response_model=list[RecentQueryOut])
async def recent_queries(user: CurrentUser, valkey: ValkeyDep, settings: SettingsDep) -> Any:
    return await RecentQueries(valkey, settings.STM_RECENT_QUERIES_TTL_DAYS).list(user.id)


@router.get("/cache/stats", response_model=CacheStatsOut)
async def cache_stats(user: CurrentUser, session: SessionDep) -> CacheStatsOut:
    now = datetime.now(UTC)
    entries, served = (
        await session.execute(
            select(
                func.count().filter(
                    SemanticCacheEntry.invalidated_at.is_(None),
                    SemanticCacheEntry.expires_at > now,
                ),
                func.coalesce(func.sum(SemanticCacheEntry.hit_count), 0),
            ).where(SemanticCacheEntry.owner_user_id == user.id)
        )
    ).one()
    rows = (
        await session.execute(
            select(CacheLookup.decision, func.count())
            .where(
                CacheLookup.user_id == user.id,
                CacheLookup.created_at > now - timedelta(days=STATS_DAYS),
            )
            .group_by(CacheLookup.decision)
        )
    ).all()
    lookups = {decision: int(n) for decision, n in rows}
    total = sum(n for d, n in lookups.items() if d != "disabled")
    return CacheStatsOut(
        entries=int(entries),
        reports_served=int(served),
        lookups=lookups,
        hit_rate=round(lookups.get("hit", 0) / total, 4) if total else None,
    )


@router.delete("/memory", response_model=ForgetOut)
async def forget_everything(
    user: CurrentUser,
    session: SessionDep,
    valkey: ValkeyDep,
    settings: SettingsDep,
    request: Request,
) -> ForgetOut:
    """Delete the user's cache entries and recent queries. Reports and runs are kept: delete
    those one by one. Nothing else is remembered about the user yet."""
    entries = await forget_user(session, valkey, user.id)
    recent = await RecentQueries(valkey, settings.STM_RECENT_QUERIES_TTL_DAYS).clear(user.id)
    await audit(
        session,
        user,
        "memory_forgotten",
        "user",
        str(user.id),
        client_ip(request),
        {"cache_entries": entries, "recent_queries": recent},
    )
    await session.commit()
    log.info("memory_forgotten", user_id=str(user.id), cache_entries=entries)
    return ForgetOut(cache_entries=entries, recent_queries=recent)


@router.post("/admin/cache/invalidate", response_model=InvalidateOut)
async def admin_invalidate(
    body: InvalidateIn,
    admin: AdminUser,
    session: SessionDep,
    settings: SettingsDep,
    request: Request,
) -> InvalidateOut:
    current = None
    if body.stale_only:
        llm_config = load_llm_config(Path(settings.LLM_CONFIG_PATH), os.environ)
        current = CacheVersions(
            settings.PIPELINE_VERSION,
            prompt_bundle_version(),
            model_config_hash(llm_config),
            settings.EMBEDDING_MODEL,
        )
    n = await invalidate(
        session, reason=body.reason, user_id=body.user_id, current_versions=current
    )
    await audit(
        session,
        admin,
        "cache_invalidated",
        "cache",
        str(body.user_id) if body.user_id else "all",
        client_ip(request),
        {"reason": body.reason, "stale_only": body.stale_only, "count": n},
    )
    await session.commit()
    log.info(
        "cache_invalidated",
        admin_id=str(admin.id),
        user_id=str(body.user_id) if body.user_id else None,
        stale_only=body.stale_only,
        reason=body.reason,
        count=n,
    )
    return InvalidateOut(invalidated=n)
