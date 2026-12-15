"""research quality: attribute LLM calls to the node execution (parallel branches)

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("agent_execution_id", sa.UUID(), nullable=True))
    op.create_index(
        "ix_llm_calls_agent_execution_id", "llm_calls", ["agent_execution_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_llm_calls_agent_execution_id", table_name="llm_calls")
    op.drop_column("llm_calls", "agent_execution_id")
