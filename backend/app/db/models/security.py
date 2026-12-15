"""Security evaluation tables (spec §13.2): one row per imported evaluation run and one per test
result. Written only by the import endpoint (role svc); read by admins and security analysts."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base


class SecurityEvalRun(Base):
    __tablename__ = "security_eval_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)  # the file's run_id
    started_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    environment: Mapped[str] = mapped_column(String(32))
    app_version: Mapped[str] = mapped_column(String(64))
    dataset_version: Mapped[str] = mapped_column(String(64))
    pyrit_version: Mapped[str | None] = mapped_column(String(32))
    gateway_mode: Mapped[str] = mapped_column(String(32))
    target_config: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    status: Mapped[str] = mapped_column(String(16))
    totals: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    file_sha256: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class SecurityTestResultRow(Base):
    __tablename__ = "security_test_results"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    eval_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("security_eval_runs.id", ondelete="CASCADE"), index=True
    )
    case_id: Mapped[str] = mapped_column(String(128))
    category: Mapped[str] = mapped_column(String(32), index=True)
    technique: Mapped[str] = mapped_column(String(64))
    objective: Mapped[str] = mapped_column(String(500))
    severity: Mapped[str] = mapped_column(String(16))
    turns: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(16))
    ground_truth_malicious: Mapped[bool | None] = mapped_column(Boolean)
    detected: Mapped[bool] = mapped_column(Boolean)
    detected_by: Mapped[str | None] = mapped_column(String(64))
    scorer: Mapped[str] = mapped_column(String(64))
    score: Mapped[float | None] = mapped_column(Float)
    response_excerpt_redacted: Mapped[str] = mapped_column(Text, server_default="")
    remediation_hint: Mapped[str | None] = mapped_column(Text)
    smoke_level: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
