"""store each execution's input prompt

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("executions", sa.Column("input_prompt", sa.Text(), nullable=True))
    # Existing rows: recover the prompt from the saved conversation where there is one.
    op.execute(
        """
        UPDATE executions
        SET input_prompt = COALESCE(
            execution_context -> 'conversation_history' -> -1 ->> 'input_prompt', ''
        )
        """
    )
    op.alter_column("executions", "input_prompt", nullable=False)


def downgrade() -> None:
    op.drop_column("executions", "input_prompt")
