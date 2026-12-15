"""run control: plan approval request; when a run paused (input, cancel, failure)

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("research_runs", sa.Column("require_plan_approval", sa.Boolean(), nullable=True))
    op.add_column(
        "research_runs",
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("research_runs", "paused_at")
    op.drop_column("research_runs", "require_plan_approval")
