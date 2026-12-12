from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import ForeignKey, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.task import Task
    from app.models.user import User


class Agent(TimestampMixin, Base):
    """Agent configuration. Executions snapshot it (``Execution.agent_config``) when created."""

    __tablename__ = "agents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Deleting a user deletes their agents.
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    system_prompt: Mapped[str | None] = mapped_column(Text)
    # Extra runtime parameters (temperature, max_tokens, ...). Validated at the API edge.
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb"), nullable=False
    )

    owner: Mapped[User] = relationship(back_populates="agents", lazy="raise")
    # Deleting an agent keeps its tasks (tasks.agent_id -> NULL, enforced by the database).
    tasks: Mapped[list[Task]] = relationship(
        back_populates="agent", passive_deletes=True, lazy="raise"
    )
    #execution:Mapped[list[Execution]] = relationship(back_populates="agent_config", lazy="raise")

    def __repr__(self) -> str:
        return f"<Agent id={self.id} name={self.name!r}>"
