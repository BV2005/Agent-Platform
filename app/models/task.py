from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import TaskStatus
from app.models.execution import Execution

if TYPE_CHECKING:
    from app.models.agent import Agent
    from app.models.user import User

_STATUS_VALUES = ", ".join(f"'{status.value}'" for status in TaskStatus)


class Task(TimestampMixin, Base):
    """A unit of work. Creating a task runs nothing; each run is an ``Execution``."""

    __tablename__ = "tasks"
    __table_args__ = (CheckConstraint(f"status IN ({_STATUS_VALUES})", name="status_valid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Deleting a user deletes their tasks.
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    # Optional link; deleting the agent un-assigns the task instead of deleting it.
    agent_id: Mapped[int | None] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String(32), default=TaskStatus.PENDING.value, server_default="pending", nullable=False
    )

    owner: Mapped[User] = relationship(back_populates="tasks", lazy="raise")
    agent: Mapped[Agent | None] = relationship(back_populates="tasks", lazy="raise")
    executions:Mapped[list[Execution]] = relationship(back_populates="task", lazy="raise",passive_deletes=True)
    def __repr__(self) -> str:
        return f"<Task id={self.id} name={self.name!r} status={self.status}>"
