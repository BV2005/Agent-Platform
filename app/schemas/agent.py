from __future__ import annotations

import json
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

_MAX_CONFIG_BYTES = 16_384


class AgentConfig(BaseModel):
    """Runtime parameters. Known keys are validated; extra keys are kept as-is."""

    model_config = ConfigDict(extra="allow")

    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, ge=0, le=1)
    max_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    stop_sequences: list[str] | None = Field(default=None, max_length=8)

    def to_storage(self) -> dict[str, Any]:
        data = self.model_dump(exclude_none=True)
        try:
            size = len(json.dumps(data))
        except (TypeError, ValueError) as exc:
            raise ValueError("config must be JSON-serialisable.") from exc
        if size > _MAX_CONFIG_BYTES:
            raise ValueError(f"config must be smaller than {_MAX_CONFIG_BYTES} bytes.")
        return data


def _lower(value: str) -> str:
    return value.lower()


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Provider = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=64),
    AfterValidator(_lower),
]
ModelId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
Description = Annotated[str, Field(max_length=2_000)]
SystemPrompt = Annotated[str, Field(max_length=20_000)]


class AgentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    description: Description | None = None
    provider: Provider
    model: ModelId
    system_prompt: SystemPrompt | None = None
    config: AgentConfig = Field(default_factory=AgentConfig)

    @field_validator("config", mode="after")
    @classmethod
    def _validate_config(cls, value: AgentConfig) -> AgentConfig:
        value.to_storage()
        return value


class AgentUpdate(BaseModel):
    """Partial update; supplied config fields are merged into the existing config."""

    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    description: Description | None = None
    provider: Provider | None = None
    model: ModelId | None = None
    system_prompt: SystemPrompt | None = None
    config: AgentConfig | None = None
    # Optimistic concurrency: the ``updated_at`` the client last saw. If the agent has changed
    # since, the update is refused with 409 instead of overwriting the newer version.
    expected_updated_at: datetime | None = Field(
        default=None,
        description="The agent's `updated_at` as last read by the client. If the agent has "
        "changed since, the update is refused with `409`. Omit to update unconditionally.",
    )

    @field_validator("config", mode="after")
    @classmethod
    def _validate_config(cls, value: AgentConfig | None) -> AgentConfig | None:
        if value is not None:
            value.to_storage()
        return value

    @model_validator(mode="after")
    def _required_fields_cannot_be_null(self) -> AgentUpdate:
        for field in ("name", "provider", "model", "config"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null.")
        return self


class AgentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    name: str
    description: str | None
    provider: str
    model: str
    system_prompt: str | None
    config: dict[str, Any]
    created_at: datetime
    updated_at: datetime


# --- Future-facing execution interfaces (AGENT-07 / AGENT-08) -------------------------
class AgentRuntimeStatus(StrEnum):
    """Agent-level status. Agents are not tracked as running; executions carry run status."""

    UNAVAILABLE = "unavailable"


class AgentStatusRead(BaseModel):
    agent_id: int
    status: AgentRuntimeStatus
    execution_enabled: bool = False
    message: str


class AgentOutputRead(BaseModel):
    agent_id: int
    available: bool = False
    output: Any | None = None
    message: str
