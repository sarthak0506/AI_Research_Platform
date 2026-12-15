"""One row per guardrail flag, mask, quarantine or block (spec §13.2 ``guardrail_events``).

An ``allow`` is never stored. ``excerpt`` is redacted before it is written: secrets and PII are
masked and it is cut to ``EXCERPT_CHARS``, so this table never holds raw identifiers or keys.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Float, ForeignKey, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base

EXCERPT_CHARS = 200


class GuardrailEvent(Base):
    __tablename__ = "guardrail_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("research_runs.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    stage: Mapped[str] = mapped_column(String(16))  # input | retrieved | tool | output
    action: Mapped[str] = mapped_column(String(16))  # flag | mask | quarantine | block
    detector: Mapped[str] = mapped_column(String(32))
    rule: Mapped[str] = mapped_column(String(64))
    score: Mapped[float | None] = mapped_column(Float)
    environment: Mapped[str] = mapped_column(String(16), server_default="app")
    excerpt: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
