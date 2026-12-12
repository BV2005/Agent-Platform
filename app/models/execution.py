from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import ExecutionStatus

if TYPE_CHECKING:
    from app.models.task import Task


# Statuses that count as "active": a task may have at most one execution in them.
ACTIVE_STATUS_SQL = "status IN ('created', 'running')"


class Execution(TimestampMixin, Base):
    __tablename__ = "executions"
    __table_args__ = (
        # Enforced by PostgreSQL, so two simultaneous requests cannot both start a task.
        Index(
            "uq_executions_one_active_per_task",
            "task_id",
            unique=True,
            postgresql_where=text(ACTIVE_STATUS_SQL),
        ),
    )

    execution_id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    task_id: Mapped[int] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    # Deleting an agent deletes its executions (the agent service refuses while one is active).
    agent_id: Mapped[int | None] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )

    agent_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
    )

    # The prompt this execution runs, stored at creation so a worker can read it later.
    input_prompt: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    status: Mapped[ExecutionStatus] = mapped_column(
        SAEnum(
            ExecutionStatus,
            name="execution_status",
            native_enum=False,
            create_constraint=True,
            length=32,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        nullable=False,
        default=ExecutionStatus.CREATED.value,
        server_default=ExecutionStatus.CREATED.value,
    )

    # none_as_null: Python None is stored as SQL NULL, not as the JSON value ``null`` (which
    # ``WHERE ... IS NULL`` would not match). The same for ``error`` below.
    execution_context: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
        default=None,
    )

    # Final model output of a completed execution.
    final_output: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
    )

    # Structured failure of a failed execution (an ``ExecutionError`` dump).
    error: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True),
        nullable=True,
        default=None,
    )

    # Provider metadata of a completed run (token usage for billing, ids for support).
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    stop_reason: Mapped[str | None] = mapped_column(String(32), nullable=True, default=None)
    response_model: Mapped[str | None] = mapped_column(String(200), nullable=True, default=None)
    provider_request_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, default=None
    )

    # Set when the execution first starts running / when it reaches a terminal status.
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    task: Mapped[Task] = relationship(
        back_populates="executions",
    )
