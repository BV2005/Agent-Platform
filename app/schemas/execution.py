from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr, StringConstraints

from app.models.enums import ExecutionStatus
from app.schemas.providers import AnthropicAuth, CatalogAccess, OpenAIAuth, catalog_access

if TYPE_CHECKING:
    from app.models.agent import Agent


class Conversation(BaseModel):
    input_prompt: str
    output_prompt: str


class ExecutionContext(BaseModel):
    execution_id: int
    conversation_history: list[Conversation] = Field(default_factory=list)


class ExecutionError(BaseModel):
    """Structured failure stored in ``Execution.error``.

    ``code``/``message``/``details`` mirror the API error envelope, so a stored failure can be
    returned to clients as-is. ``error_type`` (the exception class name) is for debugging.
    """

    code: str
    message: str
    error_type: str | None = None
    retryable: bool | None = None
    details: dict[str, Any] | None = None


class AgentSnapshot(BaseModel):
    """Complete snapshot of an Agent stored in Execution.agent_config."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    description: str | None = None
    provider: str
    model: str
    system_prompt: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    # Set when a run starts, never stored with the snapshot: whose catalog validates the run,
    # the credentials the owner chose, and (ChatGPT sign-in) the owner's access token.
    owner_id: int | None = Field(default=None, exclude=True)
    anthropic_auth: AnthropicAuth | None = Field(default=None, exclude=True)
    openai_auth: OpenAIAuth | None = Field(default=None, exclude=True)
    access_token: SecretStr | None = Field(default=None, exclude=True, repr=False)

    @property
    def access(self) -> CatalogAccess:
        """Which of the owner's catalog rows this run uses (api or chatgpt)."""
        return catalog_access(self.provider, self.openai_auth)

    @classmethod
    def from_agent(cls, agent: Agent) -> AgentSnapshot:
        """The stored fields only: the run-time owner fields are attached when a run starts."""
        stored = ("name", "description", "provider", "model", "system_prompt", "config")
        return cls.model_validate({field: getattr(agent, field) for field in stored})


def _reject_nul(value: str) -> str:
    # PostgreSQL text and JSON columns cannot store NUL; without this the insert fails as a 500.
    if "\x00" in value:
        raise ValueError("must not contain NUL (\\u0000) characters")
    return value


InputPrompt = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100_000),
    AfterValidator(_reject_nul),
]


class ExecutionCreate(BaseModel):
    """Body of ``POST /tasks/{task_id}/executions``: the prompt to run with the task's agent."""

    model_config = ConfigDict(extra="forbid")

    input_prompt: InputPrompt


INPUT_PREVIEW_CHARS = 200


class ExecutionSummary(BaseModel):
    """One execution in a list: everything except the large text fields.

    The input prompt, final output, agent snapshot and context can each be very large, so
    lists leave them out; ``GET /executions/{id}`` returns the whole execution.
    """

    execution_id: int
    task_id: int
    task_name: str
    agent_id: int | None
    agent_name: str | None = Field(description="From the agent snapshot taken at creation.")
    model: str | None = Field(description="From the agent snapshot taken at creation.")
    status: ExecutionStatus
    input_preview: str = Field(
        description=f"The first {INPUT_PREVIEW_CHARS} characters of the input prompt."
    )
    error: ExecutionError | None
    input_tokens: int | None = None
    output_tokens: int | None = None
    stop_reason: str | None = None
    response_model: str | None = None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ExecutionPage(BaseModel):
    """A page of execution summaries, newest first, plus counts by status over all pages."""

    items: list[ExecutionSummary]
    total: int = Field(description="Total number of matching executions across all pages.")
    limit: int
    offset: int
    status_counts: dict[ExecutionStatus, int] = Field(
        description="How many executions there are in each status, ignoring the status filter."
    )


class ExecutionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    execution_id: int
    task_id: int
    agent_id: int | None
    agent_config: AgentSnapshot
    input_prompt: str
    status: ExecutionStatus
    final_output: str | None
    error: ExecutionError | None
    execution_context: ExecutionContext | None
    input_tokens: int | None = None
    output_tokens: int | None = None
    stop_reason: str | None = None
    response_model: str | None = None
    provider_request_id: str | None = None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime
