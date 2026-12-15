"""/api/v1/reports (spec §18.2): the structured report and a Markdown download."""

import re
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from fastapi.responses import Response
from pydantic import BaseModel

from app.api.deps import CurrentUser, SessionDep
from app.core.errors import ApiError
from app.db.models import Report, User

router = APIRouter(prefix="/reports", tags=["reports"])


class ReportOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    version: int
    title: str
    status: str
    created_at: datetime
    structured: dict[str, Any]
    markdown: str


async def visible_report(session: SessionDep, user: User, report_id: uuid.UUID) -> Report:
    """The report if the user owns it (or is an admin), withheld or not; otherwise 404."""
    report = await session.get(Report, report_id)
    if (
        report is None
        or report.deleted_at is not None
        or (report.user_id != user.id and user.role != "admin")
    ):
        raise ApiError(404, "Report not found")
    return report


async def owned_report(session: SessionDep, user: User, report_id: uuid.UUID) -> Report:
    report = await visible_report(session, user, report_id)
    if report.status == "blocked" and user.role != "admin":
        raise ApiError(
            403,
            "Report withheld",
            detail="Too few of this report's claims were supported by its sources to show it.",
        )
    return report


@router.get("/{report_id}", response_model=ReportOut)
async def get_report(report_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> Any:
    return await owned_report(session, user, report_id)


@router.get("/{report_id}/download")
async def download_report(
    report_id: uuid.UUID,
    user: CurrentUser,
    session: SessionDep,
    format: Annotated[Literal["md"], Query()] = "md",  # pdf/docx arrive in Phase 8
) -> Response:
    report = await owned_report(session, user, report_id)
    slug = re.sub(r"[^a-z0-9]+", "-", report.title.lower()).strip("-")[:60] or "report"
    return Response(
        report.markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{slug}.{format}"'},
    )
