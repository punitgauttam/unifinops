"""index workflow_jobs.run_id (run detail shows how a run was executed)

Revision ID: 0004
Revises: 0003
"""

from __future__ import annotations

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_workflow_jobs_run_id", "workflow_jobs", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_workflow_jobs_run_id", table_name="workflow_jobs")
