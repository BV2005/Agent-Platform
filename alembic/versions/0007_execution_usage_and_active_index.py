"""execution usage metadata and one active execution per task

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTIVE = "status IN ('created', 'running')"
SUPERSEDED = (
    '{"code": "superseded", "message": "Superseded by a newer execution of the same task."}'
)


def upgrade() -> None:
    op.add_column("executions", sa.Column("input_tokens", sa.Integer(), nullable=True))
    op.add_column("executions", sa.Column("output_tokens", sa.Integer(), nullable=True))
    op.add_column("executions", sa.Column("stop_reason", sa.String(length=32), nullable=True))
    op.add_column("executions", sa.Column("response_model", sa.String(length=200), nullable=True))
    op.add_column(
        "executions", sa.Column("provider_request_id", sa.String(length=255), nullable=True)
    )
    # Before the unique index can exist, older duplicates of an active execution (possible
    # before this revision) are failed, keeping the newest one per task.
    op.execute(
        f"""
        UPDATE executions AS e
        SET status = 'failed',
            completed_at = now(),
            error = '{SUPERSEDED}'::jsonb
        WHERE e.{ACTIVE}
          AND EXISTS (
              SELECT 1 FROM executions AS newer
              WHERE newer.task_id = e.task_id
                AND newer.{ACTIVE}
                AND newer.execution_id > e.execution_id
          )
        """
    )
    op.create_index(
        "uq_executions_one_active_per_task",
        "executions",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text(ACTIVE),
    )


def downgrade() -> None:
    op.drop_index("uq_executions_one_active_per_task", table_name="executions")
    op.drop_column("executions", "provider_request_id")
    op.drop_column("executions", "response_model")
    op.drop_column("executions", "stop_reason")
    op.drop_column("executions", "output_tokens")
    op.drop_column("executions", "input_tokens")
