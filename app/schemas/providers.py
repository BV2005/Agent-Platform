from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

# Provider-neutral reason a generation stopped (adapters normalize the provider's value):
#   end_turn / stop_sequence       - complete
#   max_tokens                     - truncated at the max_tokens limit
#   context_window_exceeded        - truncated because the context window filled up
#   refusal                        - the model declined (Anthropic refusal, OpenAI content_filter)
#   tool_use / pause_turn          - the model wants a tool call / a server-tool loop paused
#   other                          - a value this code does not know yet
StopReason = Literal[
    "end_turn",
    "stop_sequence",
    "max_tokens",
    "context_window_exceeded",
    "refusal",
    "tool_use",
    "pause_turn",
    "other",
]


AnthropicAuth = Literal["api_key", "console"]
OpenAIAuth = Literal["api_key", "chatgpt"]
# Every credential a request can name: Anthropic's API key or Console sign-in, OpenAI's API key
# or the user's ChatGPT plan.
Credential = Literal["api_key", "console", "chatgpt"]
# How a catalog model is reached: through the provider's API, or on a ChatGPT plan.
CatalogAccess = Literal["api", "chatgpt"]


def catalog_access(provider: str, openai_auth: str | None) -> CatalogAccess:
    """Which catalog rows apply to a provider for a user with this OpenAI credential choice."""
    return "chatgpt" if provider == "openai" and openai_auth == "chatgpt" else "api"
ParameterType = Literal["integer", "number", "string", "string_list", "choice", "boolean"]
_SEND_AS = r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$"


class ParameterRule(BaseModel):
    """What one agent config parameter may hold for a model, and where it goes in the request.

    ``send_as`` is a dotted path into the provider request body (e.g. ``output_config.effort``);
    without it the parameter is sent under its own name.
    """

    model_config = ConfigDict(extra="forbid")

    type: ParameterType
    min: float | None = None
    max: float | None = None
    choices: list[str] | None = Field(default=None, min_length=1, max_length=50)
    max_items: int | None = Field(default=None, ge=1, le=100)
    send_as: str | None = Field(default=None, max_length=128, pattern=_SEND_AS)

    @model_validator(mode="after")
    def _consistent(self) -> "ParameterRule":
        numeric = self.type in ("integer", "number")
        if (self.min is not None or self.max is not None) and not numeric:
            raise ValueError("min and max apply only to integer and number parameters.")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("min cannot be greater than max.")
        if self.type == "choice" and not self.choices:
            raise ValueError("a choice parameter needs at least one choice.")
        if self.choices is not None and self.type != "choice":
            raise ValueError("choices apply only to choice parameters.")
        if self.max_items is not None and self.type != "string_list":
            raise ValueError("max_items applies only to string_list parameters.")
        return self


class ModelRequest(BaseModel):
    provider_name: str
    model_name: str
    system_prompt: str | None = None
    task_prompt: str
    max_tokens: int = Field(ge=1)
    # Validated agent parameters, already placed at their request-body paths (send_as).
    parameters: dict[str, Any] = Field(default_factory=dict)
    # Which credential runs this request; None: the provider default.
    credential: Credential | None = None
    # The user's own token for a "chatgpt" request. Never serialized, printed or logged.
    access_token: SecretStr | None = Field(default=None, exclude=True, repr=False)


class ModelResponse(BaseModel):
    model_name: str
    task_output: str
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    finish_reason: str | None = Field(default=None)  # raw provider value
    stop_reason: StopReason | None = None  # normalized; see StopReason
    provider_request_id: str | None = None


class ModelInfo(BaseModel):
    """One catalog model: its limits, discovered capabilities and parameter rules."""

    provider_name: str
    model_name: str
    display_name: str | None = None
    context_window: int | None = None
    max_output_tokens: int | None = None
    supports_tools: bool | None = None
    supports_vision: bool | None = None
    # Raw capability tree from the provider's models API (empty when entered by hand).
    capabilities: dict[str, Any] = Field(default_factory=dict)
    # Agent config parameters the model accepts. max_tokens is accepted (needing no rule) by
    # api models; ChatGPT-plan models do not take an output limit.
    parameters: dict[str, ParameterRule] = Field(default_factory=dict)
    access: CatalogAccess = "api"
