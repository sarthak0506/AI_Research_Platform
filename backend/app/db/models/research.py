"""Research runs and their evidence (spec §13.2). Web text lives only in sources/source_chunks."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base

EMBEDDING_DIM = 384
_UUID = UUID(as_uuid=True)


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(_UUID, primary_key=True, server_default=sa_text("gen_random_uuid()"))


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class ResearchRun(Base):
    __tablename__ = "research_runs"
    __table_args__ = (
        Index("ix_research_runs_user_created", "user_id", sa_text("created_at DESC")),
        Index(
            "uq_research_runs_user_idempotency",
            "user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=sa_text("idempotency_key IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _pk()  # also the LangGraph thread_id
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    parent_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("research_runs.id"))
    topic_masked: Mapped[str] = mapped_column(Text)  # PII masking applied from Phase 5
    topic_hash: Mapped[str] = mapped_column(String(64))
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(32), index=True, server_default="queued")
    trace_id: Mapped[str | None] = mapped_column(String(64))
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    cache_hit: Mapped[bool] = mapped_column(Boolean, server_default=sa_text("false"))
    served_from_report_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("reports.id", use_alter=True, name="fk_research_runs_served_from_report")
    )
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    config_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    pipeline_version: Mapped[str | None] = mapped_column(String(32))
    prompt_bundle_version: Mapped[str | None] = mapped_column(String(32))
    model_config_hash: Mapped[str | None] = mapped_column(String(64))
    fallback_used: Mapped[bool] = mapped_column(Boolean, server_default=sa_text("false"))
    input_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    llm_calls: Mapped[int] = mapped_column(Integer, server_default="0")
    est_cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), server_default="0")
    warnings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    require_plan_approval: Mapped[bool | None] = mapped_column(Boolean)  # None: the mode decides
    # when the run stopped progressing (waiting for input, cancelled, failed): the pause does not
    # count against the wall-clock limit after a resume; awaiting_input expires 7 days after it
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SubQuestion(Base):
    __tablename__ = "sub_questions"
    __table_args__ = (UniqueConstraint("run_id", "ordinal"),)

    id: Mapped[uuid.UUID] = _pk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_runs.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    sq_key: Mapped[str] = mapped_column(String(16))
    question: Mapped[str] = mapped_column(Text)
    queries: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    coverage: Mapped[str | None] = mapped_column(String(16))


class AgentExecution(Base):
    __tablename__ = "agent_executions"

    id: Mapped[uuid.UUID] = _pk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_runs.id", ondelete="CASCADE"), index=True
    )
    node: Mapped[str] = mapped_column(String(64))
    agent: Mapped[str] = mapped_column(String(64))
    branch_key: Mapped[str | None] = mapped_column(String(64))
    attempt: Mapped[int] = mapped_column(Integer, server_default="1")
    status: Mapped[str] = mapped_column(String(32))
    started_at: Mapped[datetime] = _now()
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    input_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    llm_calls: Mapped[int] = mapped_column(Integer, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")


class Source(Base):
    """Public web/academic documents, shared across runs (keyed on canonical URL)."""

    __tablename__ = "sources"

    id: Mapped[uuid.UUID] = _pk()
    canonical_url: Mapped[str] = mapped_column(Text, unique=True)
    url: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(String(255), index=True)
    title: Mapped[str | None] = mapped_column(Text)
    publisher: Mapped[str | None] = mapped_column(String(255))
    authors: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    published_at: Mapped[str | None] = mapped_column(String(32))
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    source_type: Mapped[str] = mapped_column(String(16), server_default="web")
    language: Mapped[str | None] = mapped_column(String(16))
    doi: Mapped[str | None] = mapped_column(String(255))
    citation_count: Mapped[int | None] = mapped_column(Integer)
    credibility_score: Mapped[float | None] = mapped_column(Float)
    http_status: Mapped[int | None] = mapped_column(Integer)
    extraction_quality: Mapped[float | None] = mapped_column(Float)
    injection_flagged: Mapped[bool] = mapped_column(Boolean, server_default=sa_text("false"))
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, server_default="{}")


class SourceChunk(Base):
    __tablename__ = "source_chunks"
    __table_args__ = (
        UniqueConstraint("source_id", "ordinal"),
        Index(
            "ix_source_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_source_chunks_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = _pk()
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    char_start: Mapped[int] = mapped_column(Integer)
    char_end: Mapped[int] = mapped_column(Integer)
    injection_score: Mapped[float | None] = mapped_column(Float)
    quarantined: Mapped[bool] = mapped_column(Boolean, server_default=sa_text("false"))
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', text)", persisted=True)
    )


class RunSource(Base):
    __tablename__ = "run_sources"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_runs.id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id"), primary_key=True)
    sub_question_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sub_questions.id"))
    relevance_score: Mapped[float | None] = mapped_column(Float)
    rank: Mapped[int | None] = mapped_column(Integer)
    citation_number: Mapped[int | None] = mapped_column(Integer)
    selected: Mapped[bool] = mapped_column(Boolean, server_default=sa_text("false"))


class Finding(Base):
    __tablename__ = "findings"

    id: Mapped[uuid.UUID] = mapped_column(_UUID, primary_key=True)  # stable_id: replay-safe
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_runs.id", ondelete="CASCADE"), index=True
    )
    sub_question_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sub_questions.id"))
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id"))
    chunk_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_chunks.id"))
    statement: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16))
    quote: Mapped[str] = mapped_column(Text)
    quote_match_score: Mapped[float] = mapped_column(Float)
    numbers: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    entities: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    cluster_id: Mapped[str | None] = mapped_column(String(64))


class Report(Base):
    __tablename__ = "reports"
    __table_args__ = (UniqueConstraint("run_id", "version"),)

    id: Mapped[uuid.UUID] = _pk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_runs.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    title: Mapped[str] = mapped_column(Text)
    structured: Mapped[dict[str, Any]] = mapped_column(JSONB)
    markdown: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default="final")
    overall_score: Mapped[float | None] = mapped_column(Float)
    confidence_label: Mapped[str | None] = mapped_column(String(16))
    cache_eligible: Mapped[bool] = mapped_column(Boolean, server_default=sa_text("false"))
    created_at: Mapped[datetime] = _now()
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Claim(Base):
    __tablename__ = "claims"

    id: Mapped[uuid.UUID] = mapped_column(_UUID, primary_key=True)
    report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reports.id", ondelete="CASCADE"), index=True
    )
    section_key: Mapped[str] = mapped_column(String(64))
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16))
    finding_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(_UUID), server_default="{}")
    verdict: Mapped[str | None] = mapped_column(String(32))
    p_entail: Mapped[float | None] = mapped_column(Float)
    p_contradict: Mapped[float | None] = mapped_column(Float)
    llm_verdict: Mapped[str | None] = mapped_column(String(32))
    confidence: Mapped[float | None] = mapped_column(Float)
    confidence_label: Mapped[str | None] = mapped_column(String(16))
    issue_type: Mapped[str | None] = mapped_column(String(32))
    notes: Mapped[str | None] = mapped_column(Text)
