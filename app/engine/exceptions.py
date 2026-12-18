"""Engine exception hierarchy.

Everything the engine raises is an :class:`EngineError`:

* :class:`EngineConfigurationError` - our side is wrong; detected before any network call.
* :class:`ProviderError` - the provider (or the network to it) failed. SDK exceptions never
  leave an adapter: ``app.engine.providers.error_translation`` turns each one into a
  ``ProviderError`` subclass that records the upstream status/type/code/request id and whether
  retrying can help.
* :class:`GenerationError` - the provider answered (HTTP 200) but the output is not a usable,
  complete result (truncated, refused, stopped for tool use, ...).

The engine knows nothing about HTTP; ``app.core.error_handlers`` maps these classes onto API
responses.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.schemas.providers import ModelResponse


class EngineError(Exception):
    """Base class for engine-level failures."""

    default_message = "The model request could not be completed."

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)

    def to_details(self) -> dict[str, Any] | None:
        """Client-safe structured details for the API error envelope (``None``: no details)."""
        return None


# ------------------------------------------------------------------------- configuration
class EngineConfigurationError(EngineError):
    """The request cannot be sent because our configuration or input is wrong."""


class ProviderNotRegisteredError(EngineConfigurationError):
    def __init__(self, provider_name: str) -> None:
        self.provider_name = provider_name
        super().__init__(f"Provider '{provider_name}' is not registered")


class ProviderApiKeyMissingError(EngineConfigurationError):
    def __init__(self, provider_name: str) -> None:
        self.provider_name = provider_name
        super().__init__(f"API key for provider '{provider_name}' is not configured")


class ProviderCredentialUnavailableError(EngineConfigurationError):
    """The credential the user chose for a provider is not set up on this server."""

    def __init__(self, provider_name: str, credential: str) -> None:
        self.provider_name = provider_name
        self.credential = credential
        if provider_name == "openai":
            message = (
                "Connecting OpenAI is turned off on this server: TOKEN_ENCRYPTION_KEY is not set."
            )
        elif credential == "console":
            message = (
                "The Anthropic Console sign-in is not set up on this server. Run "
                "`ant auth login` on the server, or choose API key in Settings."
            )
        else:
            message = (
                "No Anthropic API key is set on this server. Set ANTHROPIC_API_KEY, or "
                "choose Console sign-in in Settings."
            )
        super().__init__(message)


class ProviderNotConnectedError(EngineConfigurationError):
    """The user has not connected the provider (no API key saved and no sign-in)."""

    def __init__(self, provider_name: str = "openai") -> None:
        self.provider_name = provider_name
        super().__init__(
            "Connect OpenAI on the Models page (with your API key or ChatGPT sign-in) to run "
            "this agent."
        )


class ChatGPTSignInRequiredError(EngineConfigurationError):
    """The user connected OpenAI with ChatGPT sign-in but has no usable connection (signed
    out, or the sign-in expired or was revoked)."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(
            message
            or "Reconnect OpenAI on the Models page: your ChatGPT sign-in is no longer valid."
        )


class ModelNotInCatalogError(EngineConfigurationError):
    def __init__(self, provider_name: str, model_name: str) -> None:
        self.provider_name = provider_name
        self.model_name = model_name
        super().__init__(
            f"Model '{model_name}' is not in the catalog for provider '{provider_name}'."
        )


class UnsupportedParameterError(EngineConfigurationError, ValueError):
    """A runtime parameter (or its value) is not supported by the target model."""


class ContextBudgetExceededError(EngineConfigurationError):
    """Pre-flight check: the estimated input plus ``max_tokens`` cannot fit the context window."""

    def __init__(
        self,
        *,
        model_name: str,
        estimated_input_tokens: int,
        max_tokens: int,
        context_window: int,
    ) -> None:
        self.model_name = model_name
        self.estimated_input_tokens = estimated_input_tokens
        self.max_tokens = max_tokens
        self.context_window = context_window
        super().__init__(
            f"Estimated input (~{estimated_input_tokens} tokens) plus max_tokens ({max_tokens}) "
            f"exceeds the {context_window}-token context window of '{model_name}'."
        )

    def to_details(self) -> dict[str, Any]:
        return {
            "estimated_input_tokens": self.estimated_input_tokens,
            "max_tokens": self.max_tokens,
            "context_window": self.context_window,
        }


# ------------------------------------------------------------------------------ provider
class ProviderError(EngineError):
    """A failure reported by - or while talking to - a model provider.

    ``retryable`` says whether sending the same request again later could succeed. The SDK
    clients have already retried transient failures (``PROVIDER_MAX_RETRIES``) before this is
    raised, so it is guidance for the *caller*, not a request to retry immediately.
    ``provider_message`` is the raw upstream text: log it, never return it to API clients.
    """

    retryable_by_default = False
    message_template = "Request to provider '{provider}' failed"

    def __init__(
        self,
        provider_name: str,
        message: str | None = None,
        *,
        http_status: int | None = None,
        provider_error_type: str | None = None,
        provider_error_code: str | None = None,
        provider_request_id: str | None = None,
        provider_message: str | None = None,
        retryable: bool | None = None,
        retry_after: float | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.http_status = http_status
        self.provider_error_type = provider_error_type
        self.provider_error_code = provider_error_code
        self.provider_request_id = provider_request_id
        self.provider_message = provider_message
        self.retryable = self.retryable_by_default if retryable is None else retryable
        self.retry_after = retry_after
        super().__init__(message or self.message_template.format(provider=provider_name))

    def to_details(self) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "provider_request_id": self.provider_request_id,
            "retryable": self.retryable,
            "retry_after": self.retry_after,
        }

    def log_fields(self) -> dict[str, Any]:
        """Everything worth logging, including the raw upstream message."""
        return {
            "provider": self.provider_name,
            "provider_status": self.http_status,
            "provider_error_type": self.provider_error_type,
            "provider_error_code": self.provider_error_code,
            "provider_request_id": self.provider_request_id,
            "provider_message": self.provider_message,
            "retryable": self.retryable,
            "retry_after": self.retry_after,
        }


class ProviderConnectionError(ProviderError):
    retryable_by_default = True
    message_template = "Connection failed for provider '{provider}'"


class ProviderTimeoutError(ProviderConnectionError):
    """The client stopped waiting (SDK timeout) or the provider answered 408."""

    message_template = "Request to provider '{provider}' timed out"


class ProviderRequestError(ProviderError):
    """4xx: the provider refused this request; sending it unchanged will fail again."""

    message_template = "Provider '{provider}' rejected the request"


class ProviderInvalidRequestError(ProviderRequestError):
    message_template = "Invalid request for provider '{provider}'"


class ContextLengthExceededError(ProviderInvalidRequestError):
    message_template = "The input exceeds the model's context window on provider '{provider}'"


class ProviderPayloadTooLargeError(ProviderRequestError):
    message_template = "Request is too large for provider '{provider}'"


class ProviderAuthenticationError(ProviderRequestError):
    message_template = "Authentication failed for provider '{provider}'"


class ProviderPermissionError(ProviderRequestError):
    message_template = "Permission denied by provider '{provider}'"


class ChatGPTNotEligibleError(ProviderPermissionError):
    message_template = "This ChatGPT account cannot use its plan in other apps."


class ChatGPTSignInRejectedError(ProviderAuthenticationError):
    message_template = (
        "ChatGPT did not accept your sign-in. If this keeps happening, sign in with ChatGPT "
        "again in Settings."
    )


class ChatGPTUnsupportedFieldError(ProviderInvalidRequestError):
    message_template = "ChatGPT plan usage does not support part of this request."


class ProviderModelNotFoundError(ProviderRequestError):
    message_template = "Provider '{provider}' could not find the requested model or resource"


class ProviderConflictError(ProviderRequestError):
    retryable_by_default = True
    message_template = "Provider '{provider}' reported a conflicting concurrent change"


class ProviderQuotaExceededError(ProviderError):
    """Billing, credit, spend or usage caps. Retrying cannot help until limits change."""

    message_template = "Quota exhausted for provider '{provider}'"


class ProviderBillingError(ProviderQuotaExceededError):
    message_template = "Billing or credit problem with provider '{provider}'"


class ProviderSpendLimitError(ProviderQuotaExceededError):
    message_template = "Spend or usage limit reached for provider '{provider}'"


class ChatGPTUsageLimitError(ProviderQuotaExceededError):
    message_template = (
        "Your ChatGPT plan's usage limit is reached. Check it at "
        "https://chatgpt.com/settings/usage."
    )


class RateLimitError(ProviderError):
    retryable_by_default = True
    message_template = "Rate limit exceeded for provider '{provider}'"


class ProviderServerError(ProviderError):
    retryable_by_default = True
    message_template = "Provider '{provider}' returned a server error"


class ProviderOverloadedError(ProviderServerError):
    message_template = "Provider '{provider}' is overloaded"


class ProviderGatewayTimeoutError(ProviderServerError):
    message_template = "Provider '{provider}' timed out while processing the request"


class ProviderResponseError(ProviderError):
    """The provider answered, but the response could not be parsed or used."""

    message_template = "Provider '{provider}' returned a response that could not be used"


class UnexpectedProviderError(ProviderError):
    """Catch-all, so no raw SDK or Python exception ever escapes an adapter."""

    message_template = "Unexpected error while calling provider '{provider}'"


# ---------------------------------------------------------------------------- generation
class GenerationError(EngineError):
    """The provider answered (HTTP 200) but the output is not a usable, complete result."""

    message_template = "'{model}' did not produce a usable response."

    def __init__(
        self,
        provider_name: str,
        model_name: str | None = None,
        *,
        stop_reason: str | None = None,
        partial_output: str | None = None,
        provider_request_id: str | None = None,
        message: str | None = None,
        response: ModelResponse | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.model_name = model_name
        self.stop_reason = stop_reason
        self.partial_output = partial_output
        self.provider_request_id = provider_request_id
        # The provider's full answer (partial text and token usage), so a failed run can
        # still record what was generated and what it cost. Never sent to API clients.
        self.response = response
        super().__init__(
            message
            or self.message_template.format(model=model_name or provider_name, reason=stop_reason)
        )

    def to_details(self) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "model": self.model_name,
            "stop_reason": self.stop_reason,
            "provider_request_id": self.provider_request_id,
        }


class OutputTruncatedError(GenerationError):
    message_template = (
        "The response from '{model}' was cut off at the max_tokens limit; "
        "increase max_tokens in the agent configuration."
    )


class ContextWindowExhaustedError(OutputTruncatedError):
    message_template = (
        "The response from '{model}' was cut off because the context window filled up."
    )


class ContentRefusedError(GenerationError):
    message_template = "'{model}' declined to produce a response."


class IncompleteResponseError(GenerationError):
    message_template = (
        "'{model}' stopped before finishing ({reason}); "
        "tool use and paused turns are not supported yet."
    )


# ----------------------------------------------------------------------------- lifecycle
class ProviderCleanupError(EngineError):
    def __init__(self, failures: list[tuple[str, BaseException]]) -> None:
        self.failures = failures
        names = ", ".join(name for name, _ in failures)
        super().__init__(f"Failed to close provider adapters: {names}")
