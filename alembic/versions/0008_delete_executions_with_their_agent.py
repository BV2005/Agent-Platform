"""deleting an agent deletes its executions

``executions.agent_id`` changes from ON DELETE SET NULL to ON DELETE CASCADE. Executions whose
agent was deleted before this revision (``agent_id`` already NULL) are left as they are.

Revision ID: 0008
Revises: 0007
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK = "fk_executions_agent_id_agents"


def _replace_agent_fk(ondelete: str) -> None:
    op.drop_constraint(FK, "executions", type_="foreignkey")
    op.create_foreign_key(FK, "executions", "agents", ["agent_id"], ["id"], ondelete=ondelete)


def upgrade() -> None:
    _replace_agent_fk("CASCADE")


def downgrade() -> None:
    _replace_agent_fk("SET NULL")
