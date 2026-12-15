"""/api/v1/users: the user list (admin) and "export my data" (any signed-in user)."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select, update

from app.api.deps import (
    CurrentUser,
    SessionDep,
    SettingsDep,
    ValkeyDep,
    client_ip,
    require_roles,
)
from app.api.v1.auth import UserOut
from app.cache.recent import RecentQueries
from app.core.errors import ApiError
from app.db.models import (
    Evaluation,
    RefreshToken,
    Report,
    ResearchRun,
    SemanticCacheEntry,
    User,
)
from app.db.repositories.users import UserRepository
from app.services.admin import audit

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


class UserPatchIn(BaseModel):
    role: Literal["user", "admin", "security_analyst"] | None = None
    is_active: bool | None = None


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: uuid.UUID,
    body: UserPatchIn,
    admin: AdminUser,
    session: SessionDep,
    request: Request,
) -> Any:
    """Change a user's role or active flag (audited). An admin cannot change their own account,
    so the last admin cannot lock everyone out by accident. A deactivated user's sessions end:
    their refresh tokens are revoked and the next request with an access token is refused."""
    if user_id == admin.id:
        raise ApiError(409, "Cannot change your own account", "Ask another admin to do it.")
    target = await session.get(User, user_id)
    if target is None or target.deleted_at is not None:
        raise ApiError(404, "Not found", "no such user")
    before = {"role": target.role, "is_active": target.is_active}
    if body.role is not None:
        target.role = body.role
    if body.is_active is not None:
        target.is_active = body.is_active
        if not body.is_active:
            await session.execute(
                update(RefreshToken)
                .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
                .values(revoked_at=datetime.now(UTC))
            )
    after = {"role": target.role, "is_active": target.is_active}
    if after != before:
        await audit(
            session,
            admin,
            "user_updated",
            "user",
            str(user_id),
            client_ip(request),
            {"before": before, "after": after},
        )
    await session.commit()
    return target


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
