from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.auth import Email, FullName
from app.schemas.providers import AnthropicAuth, OpenAIAuth


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str | None
    anthropic_auth: AnthropicAuth = Field(
        description="Which server credential runs your Anthropic requests: api_key or console."
    )
    openai_auth: OpenAIAuth = Field(
        description=(
            "Which credential runs your OpenAI requests: api_key (the server's key) or chatgpt "
            "(your own ChatGPT plan, through Sign in with ChatGPT)."
        )
    )
    created_at: datetime
    updated_at: datetime


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email | None = None
    full_name: FullName | None = None
    anthropic_auth: AnthropicAuth | None = None
    openai_auth: OpenAIAuth | None = None

    @model_validator(mode="after")
    def _email_cannot_be_null(self) -> UserUpdate:
        if "email" in self.model_fields_set and self.email is None:
            raise ValueError("email cannot be null.")
        for field in ("anthropic_auth", "openai_auth"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null.")
        return self
