"""/api/v1/reports (spec §18.2): the structured report, its claims with their evidence,
downloads (Markdown, PDF, DOCX) and deletion."""

import re
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update

from app.api.deps import CurrentUser, SessionDep, SettingsDep
from app.core.errors import ApiError
from app.db.models import Claim, Finding, Report, ReportExport, RunSource, Source, User
from app.reports.exports import MEDIA_TYPES
from app.services.exports import ExportService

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


class CitedSource(BaseModel):
    number: int | None
    title: str | None
    publisher: str | None
    domain: str
    url: str
    published_at: str | None
    source_type: str


class Evidence(BaseModel):
    finding_id: uuid.UUID
    quote: str
    source: CitedSource


class ClaimOut(BaseModel):
    id: uuid.UUID
    section_key: str
    ordinal: int
    text: str
    kind: str
    verdict: str | None
    confidence: float | None
    confidence_label: str | None
    issue_type: str | None
    evidence: list[Evidence]


@router.get("/{report_id}/claims", response_model=list[ClaimOut])
async def report_claims(report_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> Any:
    """Every claim with the quotes and sources behind it (for citation popovers)."""
    report = await owned_report(session, user, report_id)
    claims = (
        await session.scalars(
            select(Claim)
            .where(Claim.report_id == report.id)
            .order_by(Claim.section_key, Claim.ordinal)
        )
    ).all()
    finding_ids = {f for c in claims for f in c.finding_ids}
    rows = (
        await session.execute(
            select(Finding.id, Finding.quote, Source, RunSource.citation_number)
            .join(Source, Source.id == Finding.source_id)
            .outerjoin(
                RunSource,
                (RunSource.source_id == Finding.source_id) & (RunSource.run_id == report.run_id),
            )
            .where(Finding.id.in_(finding_ids), Finding.run_id == report.run_id)
        )
    ).all()
    evidence = {
        fid: Evidence(
            finding_id=fid,
            quote=quote,
            source=CitedSource(
                number=number,
                title=src.title,
                publisher=src.publisher,
                domain=src.domain,
                url=src.url,
                published_at=src.published_at,
                source_type=src.source_type,
            ),
        )
        for fid, quote, src, number in rows
    }
    return [
        ClaimOut(
            id=c.id,
            section_key=c.section_key,
            ordinal=c.ordinal,
            text=c.text,
            kind=c.kind,
            verdict=c.verdict,
            confidence=c.confidence,
            confidence_label=c.confidence_label,
            issue_type=c.issue_type,
            evidence=[evidence[f] for f in c.finding_ids if f in evidence],
        )
        for c in claims
    ]


@router.get("/{report_id}/download")
async def download_report(
    report_id: uuid.UUID,
    user: CurrentUser,
    session: SessionDep,
    settings: SettingsDep,
    format: Annotated[Literal["md", "pdf", "docx"], Query()] = "md",
) -> Response:
    report = await owned_report(session, user, report_id)
    data = await ExportService(session, settings.EXPORT_DIR).get(report, format)
    slug = re.sub(r"[^a-z0-9]+", "-", report.title.lower()).strip("-")[:60] or "report"
    return Response(
        data,
        media_type=MEDIA_TYPES[format],
        headers={"Content-Disposition": f'attachment; filename="{slug}.{format}"'},
    )


@router.delete("/{report_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_report(
    report_id: uuid.UUID, user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> None:
    """Withdraw a report: it is no longer shown, downloaded or served from the cache. Its generated
    files are deleted now; the row is kept (soft delete) so the run's history stays consistent."""
    report = await visible_report(session, user, report_id)
    await session.execute(
        update(Report).where(Report.id == report.id).values(deleted_at=func.now())
    )
    await session.execute(delete(ReportExport).where(ReportExport.report_id == report.id))
    await session.commit()
    ExportService(session, settings.EXPORT_DIR).remove_files(report.id)
