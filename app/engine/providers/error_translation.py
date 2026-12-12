"""Translate provider SDK exceptions into the engine's error hierarchy.

Each adapter wraps its SDK call as::

    try:
        response = await self.client....create(...)
    except EngineError:
        raise
    except Exception as exc:
        raise translate_<provider>_error(exc) from exc

Classification goes from the most to the least specific signal:

1. stable machine-readable codes (Anthropic ``error.details.error_code``/``error.type``,
   OpenAI ``error.code``/``error.type``),
2. the HTTP status,
3. a catch-all (:class:`UnexpectedProviderError`) - nothing raw ever escapes.

Message text is matched in exactly two places where no stable code exists: Anthropic's
"prompt is too long" (context overflow) and Anthropic's 400 for a spend limit you set.

References: https://platform.claude.com/docs/en/api/errors and
https://developers.openai.com/api/docs/guides/error-codes
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import anthropic
import openai

from app.engine.exceptions import (
    ContentRefusedError,
    ContextLengthExceededError,
    EngineError,
    OutputTruncatedError,
    ProviderAuthenticationError,
    ProviderBillingError,
    ProviderConflictError,
    ProviderConnectionError,
    ProviderError,
    ProviderGatewayTimeoutError,
    ProviderInvalidRequestError,
    ProviderModelNotFoundError,
    ProviderOverloadedError,
    ProviderPayloadTooLargeError,
    ProviderPermissionError,
    ProviderQuotaExceededError,
    ProviderResponseError,
    ProviderServerError,
    ProviderSpendLimitError,
    ProviderTimeoutError,
    RateLimitError,
    UnexpectedProviderError,
)

ANTHROPIC = "anthropic"
OPENAI = "openai"

# Error types / codes, matched against both the provider's ``type`` and ``code`` fields.
_BILLING_CODES = frozenset(
    {
        "billing_error",  # Anthropic 402 error.type
        "insufficient_quota",  # OpenAI
        "credit_balance_exhausted",  # OpenAI
        "billing_hard_limit_reached",  # OpenAI (legacy)
        "billing_not_active",  # OpenAI (legacy)
    }
)
_SPEND_LIMIT_CODES = frozenset(
    {
        "enforced_spend_limit_reached",  # Anthropic error.details.error_code (429)
        "contract_spend_limit_reached",  # Anthropic (429)
        "linked_organization_spend_limit_reached",  # Anthropic (402)
        "organization_spend_limit_exceeded",  # OpenAI (429)
        "project_spend_limit_exceeded",  # OpenAI (429)
        "api_key_spend_limit_exceeded",  # OpenAI (429)
        "organization_usage_limit_exceeded",  # OpenAI (429)
    }
)
_CONTEXT_CODES = frozenset({"context_length_exceeded"})  # OpenAI 400
_OVERLOADED_CODES = frozenset(
    {"overloaded_error", "server_is_overloaded", "service_unavailable_error"}
)
_TIMEOUT_CODES = frozenset({"timeout_error"})  # Anthropic: 504, or 500 past the time limit

# Anthropic has no stable code for an over-long prompt ("prompt is too long: N tokens > M").
_CONTEXT_MESSAGE = re.compile(
    r"prompt is too long|maximum context length|context (?:window|length|limit)"
    r"|too many (?:input )?tokens",
    re.IGNORECASE,
)
# Anthropic answers 400 (not 429) when an organization/workspace spend limit you set is hit.
_SPEND_MESSAGE = re.compile(r"spend(?:ing)? limit|usage limit", re.IGNORECASE)

_BY_STATUS: dict[int, type[ProviderError]] = {
    401: ProviderAuthenticationError,
    403: ProviderPermissionError,
    404: ProviderModelNotFoundError,
    408: ProviderTimeoutError,
    409: ProviderConflictError,
    413: ProviderPayloadTooLargeError,
    429: RateLimitError,
    431: ProviderPayloadTooLargeError,
    499: ProviderConnectionError,
}

_TRANSPORT_MODULES = frozenset({"httpx", "httpx2", "httpcore", "h11", "h2", "anyio"})


@dataclass(frozen=True)
class _Facts:
    """Provider-neutral view of an error response."""

    status: int | None
    type: str | None
    code: str | None
    message: str | None
    request_id: str | None
    retry_after: float | None
    should_retry: bool | None


# ---------------------------------------------------------------------------- headers
def _header(headers: Any, name: str) -> str | None:
    if headers is None:
        return None
    try:
        value = headers.get(name)
    except Exception:  # noqa: BLE001 - header access must never mask the real error
        return None
    return value if isinstance(value, str) and value else None


def parse_retry_after(headers: Any) -> float | None:
    """Seconds to wait from ``retry-after-ms`` / ``retry-after`` (delta-seconds or HTTP date)."""
    raw_ms = _header(headers, "retry-after-ms")
    if raw_ms is not None:
        try:
            value = float(raw_ms) / 1000
        except ValueError:
            pass
        else:
            if value >= 0:
                return value

    raw = _header(headers, "retry-after")
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError:
        pass
    else:
        return value if value >= 0 else None
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def _should_retry(headers: Any) -> bool | None:
    """The provider's explicit ``x-should-retry`` verdict, if any."""
    value = (_header(headers, "x-should-retry") or "").lower()
    return {"true": True, "false": False}.get(value)


def _str_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


# ----------------------------------------------------------------------- classification
def _classify(provider: str, facts: _Facts) -> ProviderError:
    labels = {label for label in (facts.type, facts.code) if label}
    status = facts.status
    message = facts.message or ""

    error_class: type[ProviderError]
    # Spend-limit codes first: OpenAI sends them with the broader type "insufficient_quota".
    if labels & _SPEND_LIMIT_CODES or (status == 400 and _SPEND_MESSAGE.search(message)):
        error_class = ProviderSpendLimitError
    elif status == 402 or labels & _BILLING_CODES:
        error_class = ProviderBillingError
    elif labels & _CONTEXT_CODES or (status in (400, 422) and _CONTEXT_MESSAGE.search(message)):
        error_class = ContextLengthExceededError
    elif labels & _OVERLOADED_CODES or status in (503, 529):
        error_class = ProviderOverloadedError
    elif labels & _TIMEOUT_CODES or status == 504:
        error_class = ProviderGatewayTimeoutError
    elif status in _BY_STATUS:
        error_class = _BY_STATUS[status]
    elif status is not None and status >= 500:
        error_class = ProviderServerError
    elif status is not None and status >= 400:
        error_class = ProviderInvalidRequestError
    else:
        error_class = UnexpectedProviderError

    # The provider's x-should-retry header wins, except for quota errors: retrying a billing
    # or spend-cap error cannot succeed until someone changes the limits.
    retryable = (
        False if issubclass(error_class, ProviderQuotaExceededError) else facts.should_retry
    )
    return error_class(
        provider,
        http_status=status,
        provider_error_type=facts.type,
        provider_error_code=facts.code,
        provider_request_id=facts.request_id,
        provider_message=facts.message,
        retryable=retryable,
        retry_after=facts.retry_after,
    )


def _translate_non_status(
    provider: str,
    exc: BaseException,
    *,
    timeout_error: type[BaseException],
    connection_error: type[BaseException],
    response_validation_error: type[BaseException],
) -> ProviderError:
    """Errors without an HTTP error response: timeouts, network failures, bad payloads, bugs."""
    detail = f"{type(exc).__name__}: {exc}"
    if isinstance(exc, (timeout_error, TimeoutError)):
        return ProviderTimeoutError(provider, provider_message=detail)
    if isinstance(exc, (connection_error, ConnectionError)) or (
        type(exc).__module__.split(".")[0] in _TRANSPORT_MODULES
    ):
        return ProviderConnectionError(provider, provider_message=detail)
    if isinstance(exc, response_validation_error):
        return ProviderResponseError(provider, provider_message=detail)
    return UnexpectedProviderError(provider, provider_message=detail)


# ---------------------------------------------------------------------------- anthropic
def translate_anthropic_error(exc: BaseException) -> EngineError:
    if isinstance(exc, EngineError):
        return exc
    if isinstance(exc, anthropic.APIStatusError):
        headers = getattr(exc.response, "headers", None)
        return _classify(
            ANTHROPIC,
            _Facts(
                status=exc.status_code,
                type=_str_or_none(getattr(exc, "type", None)),
                code=_str_or_none(getattr(exc, "error_code", None)),
                message=_str_or_none(getattr(exc, "api_message", None)) or str(exc),
                request_id=_str_or_none(getattr(exc, "request_id", None))
                or _header(headers, "request-id"),
                retry_after=parse_retry_after(headers),
                should_retry=_should_retry(headers),
            ),
        )
    return _translate_non_status(
        ANTHROPIC,
        exc,
        timeout_error=anthropic.APITimeoutError,
        connection_error=anthropic.APIConnectionError,
        response_validation_error=anthropic.APIResponseValidationError,
    )


# ------------------------------------------------------------------------------- openai
def translate_openai_error(exc: BaseException) -> EngineError:
    if isinstance(exc, EngineError):
        return exc
    # Raised by the SDK's parse helpers instead of returning a truncated/filtered completion.
    if isinstance(exc, openai.LengthFinishReasonError):
        return OutputTruncatedError(OPENAI, stop_reason="max_tokens")
    if isinstance(exc, openai.ContentFilterFinishReasonError):
        return ContentRefusedError(OPENAI, stop_reason="refusal")
    if isinstance(exc, openai.APIStatusError):
        headers = getattr(exc.response, "headers", None)
        body = exc.body if isinstance(exc.body, Mapping) else {}
        return _classify(
            OPENAI,
            _Facts(
                status=exc.status_code,
                type=_str_or_none(getattr(exc, "type", None)),
                code=_str_or_none(getattr(exc, "code", None)),
                message=_str_or_none(body.get("message")) or str(exc),
                request_id=_str_or_none(getattr(exc, "request_id", None))
                or _header(headers, "x-request-id"),
                retry_after=parse_retry_after(headers),
                should_retry=_should_retry(headers),
            ),
        )
    return _translate_non_status(
        OPENAI,
        exc,
        timeout_error=openai.APITimeoutError,
        connection_error=openai.APIConnectionError,
        response_validation_error=openai.APIResponseValidationError,
    )
