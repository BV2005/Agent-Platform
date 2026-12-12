from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.enums import TaskStatus

TaskName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
TaskDescription = Annotated[str, Field(max_length=10_000)]


class TaskCreate(BaseModel):
    """New task. ``status`` is not accepted: it starts ``pending`` and follows its executions."""

    model_config = ConfigDict(extra="forbid")
    name: TaskName
    description: TaskDescription | None = None
    agent_id: int | None = Field(default=None, ge=1, le=2_147_483_647)


class TaskUpdate(BaseModel):
    """Partial update. Send ``"agent_id": null`` to detach the task from its agent.

    ``status`` is not accepted: only executions move a task between statuses.
    """

    model_config = ConfigDict(extra="forbid")

    name: TaskName | None = None
    description: TaskDescription | None = None
    agent_id: int | None = Field(default=None, ge=1, le=2_147_483_647)

    @model_validator(mode="after")
    def _required_fields_cannot_be_null(self) -> TaskUpdate:
        for field in ("name",):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null.")
        return self


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    agent_id: int | None
    name: str
    description: str | None
    status: TaskStatus
    created_at: datetime
    updated_at: datetime
