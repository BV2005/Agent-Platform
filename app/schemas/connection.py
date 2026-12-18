"""Connecting a provider: each user's own API key, or Sign in with ChatGPT."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

# The providers users can connect, in the order shown. Anthropic's code stays but it is not
# offered for now.
CONNECTABLE_PROVIDERS = ("openai",)
PROVIDER_LABELS = {"openai": "OpenAI"}

ConnectableProvider = Literal["openai"]
ConnectionMethod = Literal["api_key", "chatgpt"]
ConnectionState = Literal["not_connected", "connected", "expired"]


class SignInAttempt(BaseModel):
    state: Literal["idle", "pending", "failed"]
    message: str | None = Field(default=None, description="Why the last attempt failed.")


class AgentRef(BaseModel):
    id: int
    name: str
    model: str


class ProviderStatus(BaseModel):
    name: str
    label: str
    available: bool = Field(
        description="Whether this server can connect it (needs TOKEN_ENCRYPTION_KEY)."
    )
    state: ConnectionState = Field(
        description=(
            "connected; expired (ChatGPT sign-in no longer valid: reconnect); or not_connected."
        )
    )
    method: ConnectionMethod | None = Field(
        default=None, description="How you connected it; null when not connected."
    )
    key_hint: str | None = Field(
        default=None, description="Last 4 characters of your saved API key."
    )
    account_email: str | None = Field(default=None, description="Your ChatGPT account's email.")
    sign_in: SignInAttempt
    agents: list[AgentRef] = Field(
        default_factory=list,
        description="Your agents on this connection's models: they stop working if you "
        "disconnect or switch method.",
    )


class ApiKeyConnect(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_key: SecretStr = Field(description="Your own OpenAI API key. Never returned.")

    def value(self) -> str:
        return self.api_key.get_secret_value().strip()


class SignInStart(BaseModel):
    authorize_url: str = Field(description="Open this in the browser to sign in with ChatGPT.")
