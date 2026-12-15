"""/api/v1/admin (spec §18.4-18.7, plan T9.5). Admin only, except guardrail events, which a
security analyst may read too. Reads come from :class:`AdminService`; changes are audited."""

import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import desc, select, update

from app.api.deps import (
    CurrentUser,
    SessionDep,
    SettingsDep,
    ValkeyDep,
    client_ip,
    require_roles,
)
from app.api.v1.health import collect_checks
from app.core.config_files import ConfigError
from app.core.errors import ApiError
from app.db.models import SemanticCacheEntry, User
from app.llm.aliases import LlmConfig, load_llm_config
from app.observability.tracing import langfuse_trace_url
from app.services.admin import (
    ActiveRunOut,
    AdminService,
    AgentPerfOut,
    AliasOut,
    AliasPatchIn,
    AuditOut,
    CacheStatsAdminOut,
    ErrorOut,
    EvaluationsAdminOut,
    GatewayStatusOut,
    GuardrailEventsOut,
    MemoryStatsOut,
    OverviewOut,
    RunDetailOut,
    RunRowOut,
    UsageRowOut,
    ValkeyStatsOut,
    audit,
)

router = APIRouter(prefix="/admin", tags=["admin"])
models_router = APIRouter(tags=["models"])
AdminUser = Annotated[User, Depends(require_roles("admin"))]
GuardrailReader = Annotated[User, Depends(require_roles("admin", "security_analyst"))]
Days = Annotated[int, Query(ge=1, le=90)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


def llm_config(settings: SettingsDep) -> LlmConfig:
    return load_llm_config(Path(settings.LLM_CONFIG_PATH), os.environ)


LlmConfigDep = Annotated[LlmConfig, Depends(llm_config)]


class LinksOut(BaseModel):
    tracing_enabled: bool
    langfuse: str | None
    grafana: str | None
    prometheus: str | None


class CacheEntryOut(BaseModel):
    id: uuid.UUID
    owner_user_id: uuid.UUID
    scope: str
    mode: str
    quality_score: float
    freshness_class: str
    hit_count: int
    created_at: datetime
    expires_at: datetime
    last_hit_at: datetime | None
    invalidated_at: datetime | None
    invalidated_reason: str | None


@router.get("/overview", response_model=OverviewOut)
async def overview(_: AdminUser, session: SessionDep) -> Any:
    return await AdminService(session).overview()


@router.get("/runs/active", response_model=list[ActiveRunOut])
async def active_runs(_: AdminUser, session: SessionDep) -> Any:
    return await AdminService(session).active_runs()


@router.get("/runs", response_model=list[RunRowOut])
async def runs(
    _: AdminUser,
    session: SessionDep,
    status_: Annotated[str | None, Query(alias="status", max_length=32)] = None,
    mode: Annotated[str | None, Query(max_length=16)] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Any:
    return await AdminService(session).runs(status_, mode, limit, offset)


@router.get("/runs/{run_id}", response_model=RunDetailOut)
async def run_detail(
    run_id: uuid.UUID, _: AdminUser, session: SessionDep, settings: SettingsDep
) -> Any:
    detail = await AdminService(session).run_detail(run_id)
    if detail is None:
        raise ApiError(404, "Not found", "no such run")
    if settings.TRACING_ENABLED and settings.LANGFUSE_UI_URL:
        detail.trace_url = langfuse_trace_url(
            settings.LANGFUSE_UI_URL, settings.LANGFUSE_PROJECT_ID, str(run_id)
        )
    return detail


@router.get("/agents/performance", response_model=list[AgentPerfOut])
async def agent_performance(_: AdminUser, session: SessionDep, days: Days = 7) -> Any:
    return await AdminService(session).agent_performance(days)


@router.get("/system/valkey", response_model=ValkeyStatsOut)
async def valkey_stats(_: AdminUser, session: SessionDep, valkey: ValkeyDep) -> Any:
    return await AdminService(session, valkey).valkey_stats()


class HealthOut(BaseModel):
    status: str
    checks: dict[str, str]


@router.get("/system/health", response_model=HealthOut)
async def system_health(_: AdminUser, request: Request) -> HealthOut:
    checks = await collect_checks(request.app.state)
    healthy = all(value == "ok" for value in checks.values())
    return HealthOut(status="ok" if healthy else "degraded", checks=checks)


@router.get("/system/links", response_model=LinksOut)
async def links(_: AdminUser, settings: SettingsDep) -> LinksOut:
    return LinksOut(
        tracing_enabled=settings.TRACING_ENABLED,
        langfuse=settings.LANGFUSE_UI_URL or None,
        grafana=settings.GRAFANA_UI_URL or None,
        prometheus=settings.PROMETHEUS_UI_URL or None,
    )


@router.get("/memory/stats", response_model=MemoryStatsOut)
async def memory_stats(_: AdminUser, session: SessionDep, valkey: ValkeyDep) -> Any:
    return await AdminService(session, valkey).memory_stats()


@router.get("/cache/stats", response_model=CacheStatsAdminOut)
async def cache_stats(_: AdminUser, session: SessionDep, days: Days = 30) -> Any:
    return await AdminService(session).cache_stats(days)


@router.get("/cache/entries", response_model=list[CacheEntryOut])
async def cache_entries(
    _: AdminUser,
    session: SessionDep,
    include_invalid: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Any:
    """Entry metadata only: never the query text, embedding or report."""
    q = select(SemanticCacheEntry).order_by(desc(SemanticCacheEntry.created_at))
    if not include_invalid:
        q = q.where(SemanticCacheEntry.invalidated_at.is_(None))
    return list(await session.scalars(q.limit(limit).offset(offset)))


@router.delete("/cache/entries/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def invalidate_entry(
    entry_id: uuid.UUID, admin: AdminUser, session: SessionDep, request: Request
) -> None:
    result = await session.execute(
        update(SemanticCacheEntry)
        .where(SemanticCacheEntry.id == entry_id, SemanticCacheEntry.invalidated_at.is_(None))
        .values(invalidated_at=datetime.now(UTC), invalidated_reason="admin")
    )
    if not getattr(result, "rowcount", 0):
        raise ApiError(404, "Not found", "no such valid cache entry")
    await audit(
        session, admin, "cache_entry_invalidated", "cache_entry", str(entry_id), client_ip(request)
    )
    await session.commit()


@router.get("/guardrails/events", response_model=GuardrailEventsOut)
async def guardrail_events(
    _: GuardrailReader,
    session: SessionDep,
    stage: Annotated[str | None, Query(max_length=16)] = None,
    detector: Annotated[str | None, Query(max_length=32)] = None,
    action: Annotated[str | None, Query(max_length=16)] = None,
    severity: Annotated[str | None, Query(max_length=16)] = None,
    days: Days = 30,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Any:
    return await AdminService(session).guardrail_events(
        stage=stage,
        detector=detector,
        action=action,
        severity=severity,
        days=days,
        limit=limit,
        offset=offset,
    )


@router.get("/errors", response_model=list[ErrorOut])
async def errors(_: AdminUser, session: SessionDep, limit: Limit = 50) -> Any:
    return await AdminService(session).errors(limit)


@router.get("/audit-log", response_model=list[AuditOut])
async def audit_log(
    _: AdminUser,
    session: SessionDep,
    action: Annotated[str | None, Query(max_length=64)] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Any:
    return await AdminService(session).audit_log(action, limit, offset)


@router.get("/evaluations", response_model=EvaluationsAdminOut)
async def evaluations(_: AdminUser, session: SessionDep, days: Days = 30) -> Any:
    return await AdminService(session).evaluations(days)


@router.get("/gateway/status", response_model=GatewayStatusOut)
async def gateway_status(
    _: AdminUser, session: SessionDep, valkey: ValkeyDep, config: LlmConfigDep
) -> Any:
    return await AdminService(session, valkey).gateway_status(config)


@router.get("/llm/usage", response_model=list[UsageRowOut])
async def llm_usage(_: AdminUser, session: SessionDep, days: Days = 7) -> Any:
    return await AdminService(session).llm_usage(days)


@router.patch("/models/aliases/{alias}", response_model=AliasOut)
async def patch_alias(
    alias: str,
    body: AliasPatchIn,
    admin: AdminUser,
    session: SessionDep,
    config: LlmConfigDep,
    request: Request,
) -> Any:
    service = AdminService(session)
    try:
        await service.set_alias_override(config, alias, body, admin, client_ip(request))
    except KeyError:
        raise ApiError(404, "Not found", "no such LLM alias") from None
    except ConfigError as exc:
        raise ApiError(422, "Invalid override", str(exc)) from None
    return next(a for a in await service.aliases(config) if a.alias == alias)


@models_router.get("/models/aliases", response_model=list[AliasOut])
async def aliases(
    _: CurrentUser,
    session: SessionDep,
    config: LlmConfigDep,
) -> Any:
    """The effective alias -> model mapping (read-only)."""
    return await AdminService(session).aliases(config)
