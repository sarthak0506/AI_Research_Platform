"""Report evaluations (spec §17, §18.2). Evidence checks and the model's assessment are returned
apart, and the model's part carries a notice: an LLM's judgement is not proof of accuracy."""

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import CurrentUser, SessionDep
from app.api.v1.reports import visible_report
from app.core.errors import ApiError
from app.db.models import Evaluation, EvaluationMetric, ResearchRun
from app.workflows.nodes.evaluate import JUDGE_NOTICE

router = APIRouter(tags=["evaluations"])


class MetricOut(BaseModel):
    name: str
    label: str
    kind: str
    score: float | None
    weight: float
    passed: bool | None
    explanation: str
    details: dict[str, Any]


class ModelAssessment(BaseModel):
    notice: str
    skipped_reason: str | None
    models: list[str]
    metrics: list[MetricOut]


class HallucinationOut(BaseModel):
    value: float | None
    band: str | None


class EvaluationOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    report_id: uuid.UUID
    overall_score: float | None
    band: str | None
    labels: list[str]
    gates: dict[str, Any]
    hallucination_risk: HallucinationOut
    cache_eligible: bool
    eligibility_reasons: list[str]
    evidence_checks: list[MetricOut]
    model_assessment: ModelAssessment
    failed_checks: list[str]
    weights_version: int
    evaluator_version: str
    notes: dict[str, Any]
    created_at: datetime


async def _out(session: SessionDep, evaluation: Evaluation) -> EvaluationOut:
    metrics = [
        MetricOut.model_validate(m, from_attributes=True)
        for m in await session.scalars(
            select(EvaluationMetric)
            .where(EvaluationMetric.evaluation_id == evaluation.id)
            .order_by(EvaluationMetric.weight.desc(), EvaluationMetric.name)
        )
    ]
    return EvaluationOut(
        id=evaluation.id,
        run_id=evaluation.run_id,
        report_id=evaluation.report_id,
        overall_score=evaluation.overall_score,
        band=evaluation.band,
        labels=evaluation.labels,
        gates=evaluation.gates,
        hallucination_risk=HallucinationOut(
            value=evaluation.hallucination_risk, band=evaluation.hallucination_band
        ),
        cache_eligible=evaluation.cache_eligible,
        eligibility_reasons=evaluation.eligibility_reasons,
        evidence_checks=[m for m in metrics if m.kind != "judge"],
        model_assessment=ModelAssessment(
            notice=JUDGE_NOTICE,
            skipped_reason=evaluation.judge_skipped_reason,
            models=evaluation.judge_models,
            metrics=[m for m in metrics if m.kind == "judge"],
        ),
        failed_checks=[m.name for m in metrics if m.passed is False],
        weights_version=evaluation.weights_version,
        evaluator_version=evaluation.evaluator_version,
        notes=evaluation.notes,
        created_at=evaluation.created_at,
    )


@router.get("/reports/{report_id}/evaluation", response_model=EvaluationOut)
async def report_evaluation(report_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> Any:
    """Also for a withheld report: its owner can see why it was withheld."""
    await visible_report(session, user, report_id)
    evaluation = await session.scalar(select(Evaluation).where(Evaluation.report_id == report_id))
    if evaluation is None:
        raise ApiError(404, "Evaluation not ready")
    return await _out(session, evaluation)


@router.get("/evaluations/{run_id}", response_model=EvaluationOut)
async def run_evaluation(run_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> Any:
    run = await session.get(ResearchRun, run_id)
    if run is None or (run.user_id != user.id and user.role != "admin"):
        raise ApiError(404, "Run not found")
    evaluation = await session.scalar(select(Evaluation).where(Evaluation.run_id == run_id))
    if evaluation is None:
        raise ApiError(404, "Evaluation not ready")
    return await _out(session, evaluation)
