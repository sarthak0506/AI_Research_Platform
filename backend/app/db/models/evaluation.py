"""Report evaluations (spec §13.2, §17): one row per report and one row per metric, so failed
checks are queryable (``WHERE passed = false``) and every score can be explained."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base


class Evaluation(Base):
    __tablename__ = "evaluations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)  # stable_id
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_runs.id", ondelete="CASCADE"), index=True
    )
    report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reports.id", ondelete="CASCADE"), unique=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    overall_score: Mapped[float | None] = mapped_column(Float)
    band: Mapped[str | None] = mapped_column(String(16))
    labels: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    gates: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    hallucination_risk: Mapped[float | None] = mapped_column(Float)
    hallucination_band: Mapped[str | None] = mapped_column(String(8))
    cache_eligible: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    eligibility_reasons: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    judge_alias: Mapped[str] = mapped_column(String(64))
    judge_models: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    judge_skipped_reason: Mapped[str | None] = mapped_column(Text)
    weights_version: Mapped[int] = mapped_column(Integer)
    evaluator_version: Mapped[str] = mapped_column(String(16))
    notes: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class EvaluationMetric(Base):
    __tablename__ = "evaluation_metrics"
    __table_args__ = (UniqueConstraint("evaluation_id", "name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)  # stable_id
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluations.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(8))  # G C F K Q R H D
    label: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))  # evidence | deterministic | hybrid | judge
    score: Mapped[float | None] = mapped_column(Float)
    weight: Mapped[float] = mapped_column(Float)
    passed: Mapped[bool | None] = mapped_column(Boolean, index=True)
    explanation: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
