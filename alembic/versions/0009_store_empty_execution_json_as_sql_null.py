"""store an empty execution error / context as SQL NULL

The ``error`` and ``execution_context`` columns now store Python ``None`` as SQL NULL; before,
it was written as the JSON value ``null``, which ``WHERE error IS NULL`` does not match. This
converts the rows already written that way. No schema change.

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for column in ("error", "execution_context"):
        op.execute(f"UPDATE executions SET {column} = NULL WHERE {column} = 'null'::jsonb")


def downgrade() -> None:
    # Nothing to undo: SQL NULL reads back as None, exactly as JSON null did.
    pass
