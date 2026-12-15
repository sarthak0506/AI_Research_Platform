"""/api/v1/users: the user list (admin) and "export my data" (any signed-in user)."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.api.deps import CurrentUser, SessionDep, SettingsDep, ValkeyDep, require_roles
from app.api.v1.auth import UserOut
from app.cache.recent import RecentQueries
from app.db.models import Evaluation, Report, ResearchRun, SemanticCacheEntry, User
from app.db.repositories.users import UserRepository

router = APIRouter(prefix="/users", tags=["users"])
AdminUser = Annotated[User, Depends(require_roles("admin"))]


@router.get("", response_model=list[UserOut])
async def list_users(
    _admin: AdminUser,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Any:
    return await UserRepository(session).list(limit, offset)


@router.get("/me/export")
async def export_my_data(
    user: CurrentUser, session: SessionDep, valkey: ValkeyDep, settings: SettingsDep
) -> JSONResponse:
    """Everything stored about the signed-in user, as one JSON file (spec §14.5)."""
    runs = (
        await session.scalars(
            select(ResearchRun)
            .where(ResearchRun.user_id == user.id)
            .order_by(ResearchRun.created_at)
        )
    ).all()
    reports = (
        await session.scalars(
            select(Report).where(Report.user_id == user.id, Report.deleted_at.is_(None))
        )
    ).all()
    evaluations = (
        await session.scalars(select(Evaluation).where(Evaluation.user_id == user.id))
    ).all()
    cache = (
        await session.scalars(
            select(SemanticCacheEntry).where(SemanticCacheEntry.owner_user_id == user.id)
        )
    ).all()
    recent = await RecentQueries(valkey, settings.STM_RECENT_QUERIES_TTL_DAYS).list(user.id)
    data = {
        "exported_at": datetime.now(UTC).isoformat(),
        "profile": {
            "id": str(user.id),
            "email": user.email,
            "role": user.role,
            "created_at": user.created_at.isoformat(),
        },
        "research_runs": [
            {
                "id": str(r.id),
                "topic": r.topic_masked,
                "mode": r.mode,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
                "cache_hit": r.cache_hit,
                "llm_calls": r.llm_calls,
                "input_tokens": r.input_tokens,
                "output_tokens": r.output_tokens,
            }
            for r in runs
        ],
        "reports": [
            {
                "id": str(r.id),
                "run_id": str(r.run_id),
                "title": r.title,
                "status": r.status,
                "overall_score": r.overall_score,
                "created_at": r.created_at.isoformat(),
                "markdown": r.markdown,
            }
            for r in reports
        ],
        "evaluations": [
            {
                "report_id": str(e.report_id),
                "overall_score": e.overall_score,
                "band": e.band,
                "labels": e.labels,
            }
            for e in evaluations
        ],
        "semantic_cache": [
            {
                "query": c.normalized_query,
                "mode": c.mode,
                "report_id": str(c.report_id),
                "created_at": c.created_at.isoformat(),
                "expires_at": c.expires_at.isoformat(),
            }
            for c in cache
        ],
        "recent_queries": recent,
    }
    return JSONResponse(
        data, headers={"Content-Disposition": 'attachment; filename="my-researchos-data.json"'}
    )
