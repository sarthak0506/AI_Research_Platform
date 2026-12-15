"""evaluations and evaluation_metrics: one score per report, one row per metric

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "evaluations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("report_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("overall_score", sa.Float(), nullable=True),
        sa.Column("band", sa.String(length=16), nullable=True),
        sa.Column("labels", JSONB, server_default="[]", nullable=False),
        sa.Column("gates", JSONB, server_default="{}", nullable=False),
        sa.Column("hallucination_risk", sa.Float(), nullable=True),
        sa.Column("hallucination_band", sa.String(length=8), nullable=True),
        sa.Column("cache_eligible", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("eligibility_reasons", JSONB, server_default="[]", nullable=False),
        sa.Column("judge_alias", sa.String(length=64), nullable=False),
        sa.Column("judge_models", JSONB, server_default="[]", nullable=False),
        sa.Column("judge_skipped_reason", sa.Text(), nullable=True),
        sa.Column("weights_version", sa.Integer(), nullable=False),
        sa.Column("evaluator_version", sa.String(length=16), nullable=False),
        sa.Column("notes", JSONB, server_default="{}", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["report_id"], ["reports.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("report_id"),
    )
    op.create_index("ix_evaluations_run_id", "evaluations", ["run_id"])
    op.create_index("ix_evaluations_user_id", "evaluations", ["user_id"])
    op.create_index("ix_evaluations_created_at", "evaluations", ["created_at"])
    op.create_table(
        "evaluation_metrics",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("evaluation_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=8), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("details", JSONB, server_default="{}", nullable=False),
        sa.ForeignKeyConstraint(["evaluation_id"], ["evaluations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("evaluation_id", "name"),
    )
    op.create_index("ix_evaluation_metrics_evaluation_id", "evaluation_metrics", ["evaluation_id"])
    op.create_index("ix_evaluation_metrics_passed", "evaluation_metrics", ["passed"])


def downgrade() -> None:
    op.drop_table("evaluation_metrics")
    op.drop_table("evaluations")
