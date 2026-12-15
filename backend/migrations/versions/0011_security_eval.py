"""security evaluation: security_eval_runs and security_test_results (P10 T10.4)

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "security_eval_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("started_by", sa.UUID(), nullable=True),
        sa.Column("environment", sa.String(length=32), nullable=False),
        sa.Column("app_version", sa.String(length=64), nullable=False),
        sa.Column("dataset_version", sa.String(length=64), nullable=False),
        sa.Column("pyrit_version", sa.String(length=32), nullable=True),
        sa.Column("gateway_mode", sa.String(length=32), nullable=False),
        sa.Column(
            "target_config",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "totals", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "imported_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["started_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_security_eval_runs_imported_at", "security_eval_runs", ["imported_at"], unique=False
    )
    op.create_table(
        "security_test_results",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("eval_run_id", sa.UUID(), nullable=False),
        sa.Column("case_id", sa.String(length=128), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("technique", sa.String(length=64), nullable=False),
        sa.Column("objective", sa.String(length=500), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("turns", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("ground_truth_malicious", sa.Boolean(), nullable=True),
        sa.Column("detected", sa.Boolean(), nullable=False),
        sa.Column("detected_by", sa.String(length=64), nullable=True),
        sa.Column("scorer", sa.String(length=64), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("response_excerpt_redacted", sa.Text(), server_default="", nullable=False),
        sa.Column("remediation_hint", sa.Text(), nullable=True),
        sa.Column("smoke_level", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["eval_run_id"], ["security_eval_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_security_test_results_eval_run_id",
        "security_test_results",
        ["eval_run_id"],
        unique=False,
    )
    op.create_index(
        "ix_security_test_results_category", "security_test_results", ["category"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_security_test_results_category", table_name="security_test_results")
    op.drop_index("ix_security_test_results_eval_run_id", table_name="security_test_results")
    op.drop_table("security_test_results")
    op.drop_index("ix_security_eval_runs_imported_at", table_name="security_eval_runs")
    op.drop_table("security_eval_runs")
