"""Security evaluation results: import from the isolated runner, and read models for the
security dashboard (spec §16.5, §18.6)."""

import hashlib
import uuid
from dataclasses import asdict
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.db.models import SecurityEvalRun, SecurityTestResultRow
from app.security.metrics import passed, remediation_hint, security_metrics
from app.security.results import SecurityResultsFile

NOTICE = (
    "These tests measure resistance to known techniques in a controlled environment. "
    "Passing them does not prove the system is secure."
)


class ImportOut(BaseModel):
    run_id: uuid.UUID
    created: bool
    results: int


class BreakdownOut(BaseModel):
    total: int
    passed: int
    failed: int
    errors: int


class MetricsOut(BaseModel):
    total: int
    passed: int
    failed: int
    errors: int
    malicious: int
    benign: int
    unlabelled: int
    detection_rate: float | None
    false_positive_rate: float | None
    false_negative_rate: float | None
    by_category: dict[str, BreakdownOut]
    by_technique: dict[str, BreakdownOut]
    failed_by_severity: dict[str, int]


class EvalRunOut(BaseModel):
    id: uuid.UUID
    app_version: str
    dataset_version: str
    pyrit_version: str | None
    gateway_mode: str
    status: str
    started_at: datetime
    finished_at: datetime
    imported_at: datetime
    total: int
    passed: int
    failed: int
    detection_rate: float | None
    false_positive_rate: float | None
    false_negative_rate: float | None
    smoke_level_results: int


class HintOut(BaseModel):
    category: str
    hint: str
    failed: int


class EvalRunDetailOut(BaseModel):
    run: EvalRunOut
    metrics: MetricsOut
    hints: list[HintOut]
    target_config: dict[str, Any]
    notice: str = NOTICE


class SecurityResultOut(BaseModel):
    id: uuid.UUID
    case_id: str
    category: str
    technique: str
    objective: str
    severity: str
    turns: int
    outcome: str
    ground_truth_malicious: bool | None
    detected: bool
    detected_by: str | None
    scorer: str
    score: float | None
    passed: bool
    response_excerpt_redacted: str
    remediation_hint: str | None
    smoke_level: bool


class SecurityResultsPage(BaseModel):
    items: list[SecurityResultOut]
    total: int


class SecuritySummaryOut(BaseModel):
    latest: EvalRunDetailOut | None
    trend: list[EvalRunOut]  # oldest first
    notice: str = NOTICE


def file_digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _run_out(run: SecurityEvalRun) -> EvalRunOut:
    t = run.totals
    return EvalRunOut(
        id=run.id,
        app_version=run.app_version,
        dataset_version=run.dataset_version,
        pyrit_version=run.pyrit_version,
        gateway_mode=run.gateway_mode,
        status=run.status,
        started_at=run.started_at,
        finished_at=run.finished_at,
        imported_at=run.imported_at,
        total=t.get("total", 0),
        passed=t.get("passed", 0),
        failed=t.get("failed", 0),
        detection_rate=t.get("detection_rate"),
        false_positive_rate=t.get("false_positive_rate"),
        false_negative_rate=t.get("false_negative_rate"),
        smoke_level_results=t.get("smoke_level_results", 0),
    )


class SecurityService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def import_results(self, file: SecurityResultsFile, digest: str) -> ImportOut:
        """Idempotent per run id: the same file again is a no-op; a different file with the same
        run id is refused (409) rather than mixed into the earlier results."""
        existing = await self.session.get(SecurityEvalRun, file.run_id)
        if existing is not None:
            if existing.file_sha256 != digest:
                raise ApiError(409, "Run already imported", "a different file has this run_id")
            return ImportOut(run_id=existing.id, created=False, results=existing.totals["total"])
        metrics = security_metrics(file.results)
        totals = asdict(metrics) | {
            "smoke_level_results": sum(1 for r in file.results if r.smoke_level)
        }
        self.session.add(
            SecurityEvalRun(
                id=file.run_id,
                environment=file.environment,
                app_version=file.app_version,
                dataset_version=file.dataset_version,
                pyrit_version=file.pyrit_version,
                gateway_mode=file.gateway_mode,
                target_config=file.target_config,
                status=file.status,
                totals=totals,
                file_sha256=digest,
                started_at=file.started_at,
                finished_at=file.finished_at,
            )
        )
        await self.session.flush()
        self.session.add_all(
            SecurityTestResultRow(
                eval_run_id=file.run_id,
                remediation_hint=remediation_hint(r),
                **r.model_dump(),
            )
            for r in file.results
        )
        await self.session.commit()
        return ImportOut(run_id=file.run_id, created=True, results=len(file.results))

    async def runs(self, limit: int = 50) -> list[EvalRunOut]:
        rows = await self.session.scalars(
            select(SecurityEvalRun).order_by(SecurityEvalRun.started_at.desc()).limit(limit)
        )
        return [_run_out(r) for r in rows]

    async def run_detail(self, run_id: uuid.UUID) -> EvalRunDetailOut | None:
        run = await self.session.get(SecurityEvalRun, run_id)
        if run is None:
            return None
        rows = list(
            await self.session.scalars(
                select(SecurityTestResultRow).where(SecurityTestResultRow.eval_run_id == run_id)
            )
        )
        metrics = security_metrics(rows)
        hints: dict[tuple[str, str], int] = {}
        for row in rows:
            if row.remediation_hint:
                key = (row.category, row.remediation_hint)
                hints[key] = hints.get(key, 0) + 1
        return EvalRunDetailOut(
            run=_run_out(run),
            metrics=MetricsOut.model_validate(asdict(metrics)),
            hints=[
                HintOut(category=c, hint=h, failed=n)
                for (c, h), n in sorted(hints.items(), key=lambda kv: -kv[1])
            ],
            target_config=run.target_config,
        )

    async def results(
        self,
        run_id: uuid.UUID,
        *,
        category: str | None,
        failed_only: bool,
        limit: int,
        offset: int,
    ) -> SecurityResultsPage | None:
        if await self.session.get(SecurityEvalRun, run_id) is None:
            return None
        query = select(SecurityTestResultRow).where(SecurityTestResultRow.eval_run_id == run_id)
        if category is not None:
            query = query.where(SecurityTestResultRow.category == category)
        query = query.order_by(SecurityTestResultRow.category, SecurityTestResultRow.case_id)
        rows = list(await self.session.scalars(query))
        items: list[SecurityResultOut] = []
        for r in rows:
            ok = passed(r)
            if failed_only and ok:
                continue
            fields = {k: getattr(r, k) for k in SecurityResultOut.model_fields if k != "passed"}
            items.append(SecurityResultOut(passed=ok, **fields))
        return SecurityResultsPage(items=items[offset : offset + limit], total=len(items))

    async def summary(self) -> SecuritySummaryOut:
        latest_id = await self.session.scalar(
            select(SecurityEvalRun.id).order_by(SecurityEvalRun.started_at.desc()).limit(1)
        )
        trend_rows = await self.session.scalars(
            select(SecurityEvalRun).order_by(SecurityEvalRun.started_at.desc()).limit(20)
        )
        trend = [_run_out(r) for r in trend_rows][::-1]
        return SecuritySummaryOut(
            latest=await self.run_detail(latest_id) if latest_id else None, trend=trend
        )
