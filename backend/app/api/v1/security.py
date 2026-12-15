"""Security evaluation (spec §18.6): dashboard reads for admins and security analysts, and the
service-token import used by ``make security-import``."""

import hmac
import json
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError

from app.api.deps import SessionDep, SettingsDep, require_roles
from app.core.errors import ApiError
from app.db.models import User
from app.security.results import CATEGORIES, SecurityResultsFile
from app.services.admin import audit
from app.services.security import (
    EvalRunDetailOut,
    EvalRunOut,
    ImportOut,
    SecurityResultsPage,
    SecurityService,
    SecuritySummaryOut,
    file_digest,
)

router = APIRouter(prefix="/security", tags=["security"])
internal_router = APIRouter(prefix="/internal/security", tags=["internal"])
SecurityReader = Annotated[User, Depends(require_roles("admin", "security_analyst"))]
MAX_IMPORT_BYTES = 20 * 1024 * 1024
_bearer = HTTPBearer(auto_error=False)


def require_service_token(
    settings: SettingsDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    """Role svc: the shared INTERNAL_SERVICE_TOKEN, never a user's access token."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise ApiError(401, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    expected = settings.INTERNAL_SERVICE_TOKEN.get_secret_value()
    if not expected or not hmac.compare_digest(credentials.credentials.encode(), expected.encode()):
        raise ApiError(403, "Forbidden", "service token required")


@internal_router.post(
    "/import",
    response_model=ImportOut,
    dependencies=[Depends(require_service_token)],
    responses={200: {"description": "Already imported (no change)"}},
    status_code=status.HTTP_201_CREATED,
)
async def import_results(request: Request, response: Response, session: SessionDep) -> ImportOut:
    raw = await request.body()
    if len(raw) > MAX_IMPORT_BYTES:
        raise ApiError(413, "Results file too large")
    try:
        file = SecurityResultsFile.model_validate(json.loads(raw))
    except (ValueError, ValidationError) as exc:
        errors = exc.errors(include_input=False) if isinstance(exc, ValidationError) else []
        detail = (
            "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in errors[:5])
            or "invalid JSON"
        )
        raise ApiError(422, "Invalid results file", detail) from None
    result = await SecurityService(session).import_results(file, file_digest(raw))
    if result.created:
        await audit(
            session,
            None,
            "security_results_imported",
            "security_eval_run",
            str(result.run_id),
            "",
            {"results": result.results, "app_version": file.app_version},
        )
        await session.commit()
    else:
        response.status_code = status.HTTP_200_OK  # the same file again: nothing changed
    return result


@router.get("/summary", response_model=SecuritySummaryOut)
async def summary(_: SecurityReader, session: SessionDep) -> SecuritySummaryOut:
    return await SecurityService(session).summary()


@router.get("/runs", response_model=list[EvalRunOut])
async def runs(_: SecurityReader, session: SessionDep) -> list[EvalRunOut]:
    return await SecurityService(session).runs()


@router.get("/runs/{run_id}", response_model=EvalRunDetailOut)
async def run_detail(run_id: uuid.UUID, _: SecurityReader, session: SessionDep) -> EvalRunDetailOut:
    detail = await SecurityService(session).run_detail(run_id)
    if detail is None:
        raise ApiError(404, "Not found", "no such evaluation run")
    return detail


@router.get("/runs/{run_id}/results", response_model=SecurityResultsPage)
async def run_results(
    run_id: uuid.UUID,
    _: SecurityReader,
    session: SessionDep,
    category: Annotated[str | None, Query()] = None,
    failed_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SecurityResultsPage:
    if category is not None and category not in CATEGORIES:
        raise ApiError(422, "Unknown category", category)
    page = await SecurityService(session).results(
        run_id, category=category, failed_only=failed_only, limit=limit, offset=offset
    )
    if page is None:
        raise ApiError(404, "Not found", "no such evaluation run")
    return page
