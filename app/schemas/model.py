"""The model catalog API: each user's own models, their limits and parameter rules."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_serializer,
    field_validator,
)

from app.engine.model_config import BUILTIN_PARAMETERS
from app.schemas.providers import CatalogAccess, Credential, ParameterRule

MAX_RULES_PER_MODEL = 50
# The providers this server can run. Models of any other provider are refused.
SUPPORTED_PROVIDERS = ("anthropic", "openai")
_PARAMETER_NAME = r"^[a-z][a-z0-9_]{0,63}$"


def _lower(value: str) -> str:
    return value.lower()


def _supported(value: str) -> str:
    if value not in SUPPORTED_PROVIDERS:
        raise ValueError(f"provider must be one of: {', '.join(SUPPORTED_PROVIDERS)}.")
    return value


Provider = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=64),
    AfterValidator(_lower),
    AfterValidator(_supported),
]
ModelId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
TokenCount = Annotated[int, Field(ge=1, le=100_000_000)]
ParameterName = Annotated[str, StringConstraints(pattern=_PARAMETER_NAME)]


def _check_rules(rules: dict[str, ParameterRule] | None) -> dict[str, ParameterRule] | None:
    if rules is None:
        return None
    if len(rules) > MAX_RULES_PER_MODEL:
        raise ValueError(f"a model can have at most {MAX_RULES_PER_MODEL} parameter rules.")
    builtin = BUILTIN_PARAMETERS.intersection(rules)
    if builtin:
        raise ValueError(
            f"{', '.join(sorted(builtin))} is always accepted (up to the model's output limit) "
            "and needs no rule."
        )
    return rules


class ModelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Provider
    model: ModelId
    display_name: DisplayName | None = None
    context_window: TokenCount | None = None
    max_output_tokens: TokenCount | None = None
    supports_tools: bool | None = None
    supports_vision: bool | None = None
    parameters: dict[ParameterName, ParameterRule] = Field(default_factory=dict)

    _rules = field_validator("parameters")(_check_rules)


class ModelUpdate(BaseModel):
    """Editable fields. Provider and model id are fixed: agents refer to models by them."""

    model_config = ConfigDict(extra="forbid")

    display_name: DisplayName | None = None
    context_window: TokenCount | None = None
    max_output_tokens: TokenCount | None = None
    supports_tools: bool | None = None
    supports_vision: bool | None = None
    parameters: dict[ParameterName, ParameterRule] | None = None

    _rules = field_validator("parameters")(_check_rules)


class ModelRead(BaseModel):
    id: int
    provider: str
    model: str
    display_name: str | None = None
    context_window: int | None = None
    max_output_tokens: int | None = None
    supports_tools: bool | None = None
    supports_vision: bool | None = None
    capabilities: dict[str, Any] = Field(
        default_factory=dict,
        description="Capability tree from the provider's models API; empty for manual models.",
    )
    parameters: dict[str, ParameterRule] = Field(
        default_factory=dict,
        description="Agent config parameters the model accepts. max_tokens needs no rule.",
    )
    source: Literal["manual", "discovered"]
    access: CatalogAccess = Field(
        description="api: reached through the provider's API; chatgpt: runs on your ChatGPT plan."
    )
    synced_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    agents_using: int = Field(description="How many of your agents use this model.")
    provider_configured: bool = Field(
        description="Whether this server has credentials for the provider, so runs can execute."
    )

    @field_serializer("parameters")
    def _rules_without_unset_fields(self, rules: dict[str, ParameterRule]) -> dict[str, Any]:
        return {name: rule.model_dump(exclude_none=True) for name, rule in rules.items()}


class SyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Provider


class SyncResult(BaseModel):
    provider: str
    added: int
    updated: int
    models: list[ModelRead]


class ProviderRead(BaseModel):
    name: str
    configured: bool
    credentials: list[Credential] = Field(
        default_factory=list,
        description=(
            "Which credentials this server offers: api_key and console for Anthropic, "
            "api_key and chatgpt for OpenAI."
        ),
    )
