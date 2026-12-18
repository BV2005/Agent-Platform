"""Provider error translation, generation policy and HTTP mapping. No database needed.

Provider errors are built with each SDK's own error factory from fake HTTP responses, so the
tests see exactly the exception classes and attributes the SDKs raise in production.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import anthropic
import httpx2
import openai
import pytest
from anthropic._error_classes import make_status_error as make_anthropic_status_error
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from openai.types.chat import ChatCompletion

from app.core.error_handlers import register_exception_handlers
from app.engine import exceptions as engine_errors
from app.engine.providers.adapters.anthropic import AnthropicAdapter
from app.engine.providers.base import BaseAdapter
from app.engine.providers.error_translation import (
    parse_retry_after,
    translate_anthropic_error,
    translate_openai_error,
)
from app.engine.providers.registry import ProviderRegistry
from app.harness.default_harness import DefaultHarness
from app.repositories.exceptions import ModelNotFoundError
from app.schemas.execution import AgentSnapshot, ExecutionContext
from app.schemas.providers import ModelInfo, ModelRequest, ModelResponse
from tests.conftest import openai_adapter_with_user_key

_ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
_OPENAI_URL = "https://api.openai.com/v1/chat/completions"


def _http_response(status: int, url: str, headers: dict[str, str], body: object) -> httpx2.Response:
    return httpx2.Response(
        status, headers=headers, json=body, request=httpx2.Request("POST", url)
    )


def anthropic_error(
    status: int,
    error_type: str,
    message: str = "boom",
    *,
    error_code: str | None = None,
    headers: dict[str, str] | None = None,
) -> anthropic.APIStatusError:
    error: dict[str, object] = {"type": error_type, "message": message}
    if error_code:
        error["details"] = {"error_code": error_code}
    body = {"type": "error", "error": error, "request_id": "req_anthropic"}
    response = _http_response(
        status, _ANTHROPIC_URL, {"request-id": "req_anthropic", **(headers or {})}, body
    )
    return make_anthropic_status_error(f"{status} {message}", body=body, response=response)


_OPENAI_CLIENT = openai.AsyncOpenAI(api_key="test-key")


def openai_error(
    status: int,
    *,
    code: str | None = None,
    error_type: str = "invalid_request_error",
    message: str = "boom",
    headers: dict[str, str] | None = None,
) -> openai.APIStatusError:
    body = {"error": {"message": message, "type": error_type, "param": None, "code": code}}
    response = _http_response(
        status, _OPENAI_URL, {"x-request-id": "req_openai", **(headers or {})}, body
    )
    return _OPENAI_CLIENT._make_status_error(f"Error code: {status}", body=body, response=response)


# ----------------------------------------------------------------------------- anthropic
ANTHROPIC_CASES = [
    # status, error.type, message, error_code, headers, expected class, retryable
    (400, "invalid_request_error", "messages: field required", None, {},
     engine_errors.ProviderInvalidRequestError, False),
    (400, "invalid_request_error", "prompt is too long: 210000 tokens > 200000 maximum", None, {},
     engine_errors.ContextLengthExceededError, False),
    (400, "invalid_request_error", "You have reached your specified workspace API usage limits",
     None, {}, engine_errors.ProviderSpendLimitError, False),
    (401, "authentication_error", "invalid x-api-key", None, {},
     engine_errors.ProviderAuthenticationError, False),
    (402, "billing_error", "Your credit balance is too low", None, {},
     engine_errors.ProviderBillingError, False),
    (403, "permission_error", "not allowed", None, {},
     engine_errors.ProviderPermissionError, False),
    (404, "not_found_error", "model: claude-nope", None, {},
     engine_errors.ProviderModelNotFoundError, False),
    (409, "conflict_error", "modified concurrently", None, {},
     engine_errors.ProviderConflictError, True),
    (413, "request_too_large", "too big", None, {},
     engine_errors.ProviderPayloadTooLargeError, False),
    (429, "rate_limit_error", "rate limited", None, {"retry-after": "20"},
     engine_errors.RateLimitError, True),
    (429, "rate_limit_error", "ramping too fast", "ramp_limit_exceeded", {},
     engine_errors.RateLimitError, True),
    (429, "rate_limit_error", "You have reached your API usage limits",
     "enforced_spend_limit_reached", {}, engine_errors.ProviderSpendLimitError, False),
    (500, "api_error", "internal", None, {}, engine_errors.ProviderServerError, True),
    (500, "api_error", "internal", None, {"x-should-retry": "false"},
     engine_errors.ProviderServerError, False),
    (500, "timeout_error", "time limit reached", None, {},
     engine_errors.ProviderGatewayTimeoutError, True),
    (503, "overloaded_error", "overloaded", None, {}, engine_errors.ProviderOverloadedError, True),
    (504, "timeout_error", "timed out", None, {}, engine_errors.ProviderGatewayTimeoutError, True),
    (529, "overloaded_error", "overloaded", None, {}, engine_errors.ProviderOverloadedError, True),
]


@pytest.mark.parametrize(
    ("status", "error_type", "message", "error_code", "headers", "expected", "retryable"),
    ANTHROPIC_CASES,
)
def test_anthropic_errors_are_classified(
    status, error_type, message, error_code, headers, expected, retryable
):
    sdk_error = anthropic_error(status, error_type, message, error_code=error_code, headers=headers)

    error = translate_anthropic_error(sdk_error)

    assert type(error) is expected
    assert error.retryable is retryable
    assert error.provider_name == "anthropic"
    assert error.http_status == status
    assert error.provider_error_type == error_type
    assert error.provider_error_code == error_code
    assert error.provider_request_id == "req_anthropic"
    assert error.provider_message == message


def test_anthropic_rate_limit_carries_retry_after():
    error = translate_anthropic_error(
        anthropic_error(429, "rate_limit_error", headers={"retry-after": "20"})
    )
    assert error.retry_after == 20.0


# -------------------------------------------------------------------------------- openai
OPENAI_CASES = [
    # status, code, error.type, message, expected class, retryable
    (400, "context_length_exceeded", "invalid_request_error",
     "This model's maximum context length is 128000 tokens.",
     engine_errors.ContextLengthExceededError, False),
    (400, None, "invalid_request_error", "Invalid value for 'temperature'.",
     engine_errors.ProviderInvalidRequestError, False),
    (401, "invalid_api_key", "invalid_request_error", "Incorrect API key provided",
     engine_errors.ProviderAuthenticationError, False),
    (403, "unsupported_country_region_territory", "request_forbidden", "Country not supported",
     engine_errors.ProviderPermissionError, False),
    (404, "model_not_found", "invalid_request_error", "The model does not exist",
     engine_errors.ProviderModelNotFoundError, False),
    (409, None, "invalid_request_error", "conflict", engine_errors.ProviderConflictError, True),
    (422, None, "invalid_request_error", "unprocessable",
     engine_errors.ProviderInvalidRequestError, False),
    (429, "rate_limit_exceeded", "requests", "Rate limit reached for requests",
     engine_errors.RateLimitError, True),
    (429, "slow_down", "rate_limit_error", "Please slow down", engine_errors.RateLimitError, True),
    (429, "insufficient_quota", "insufficient_quota", "You exceeded your current quota",
     engine_errors.ProviderBillingError, False),
    (429, "credit_balance_exhausted", "insufficient_quota", "No credits left",
     engine_errors.ProviderBillingError, False),
    (429, "project_spend_limit_exceeded", "insufficient_quota", "Project spend limit",
     engine_errors.ProviderSpendLimitError, False),
    (429, "organization_usage_limit_exceeded", "insufficient_quota", "Org usage limit",
     engine_errors.ProviderSpendLimitError, False),
    (500, None, "server_error", "The server had an error", engine_errors.ProviderServerError, True),
    (503, "server_is_overloaded", "service_unavailable_error", "Overloaded",
     engine_errors.ProviderOverloadedError, True),
]


@pytest.mark.parametrize(
    ("status", "code", "error_type", "message", "expected", "retryable"), OPENAI_CASES
)
def test_openai_errors_are_classified(status, code, error_type, message, expected, retryable):
    sdk_error = openai_error(status, code=code, error_type=error_type, message=message)

    error = translate_openai_error(sdk_error)

    assert type(error) is expected
    assert error.retryable is retryable
    assert error.provider_name == "openai"
    assert error.http_status == status
    assert error.provider_error_code == code
    assert error.provider_request_id == "req_openai"
    assert error.provider_message == message


def test_openai_finish_reason_exceptions_become_generation_errors():
    completion = ChatCompletion.model_construct(usage=None)
    assert isinstance(
        translate_openai_error(openai.LengthFinishReasonError(completion=completion)),
        engine_errors.OutputTruncatedError,
    )
    assert isinstance(
        translate_openai_error(openai.ContentFilterFinishReasonError()),
        engine_errors.ContentRefusedError,
    )


# --------------------------------------------------------------- non-HTTP / unexpected errors
_REQUEST = httpx2.Request("POST", _OPENAI_URL)


@pytest.mark.parametrize(
    ("translate", "error", "expected", "retryable"),
    [
        (translate_anthropic_error, anthropic.APITimeoutError(_REQUEST),
         engine_errors.ProviderTimeoutError, True),
        (translate_anthropic_error, anthropic.APIConnectionError(request=_REQUEST),
         engine_errors.ProviderConnectionError, True),
        (translate_openai_error, openai.APITimeoutError(request=_REQUEST),
         engine_errors.ProviderTimeoutError, True),
        (translate_openai_error, openai.APIConnectionError(request=_REQUEST),
         engine_errors.ProviderConnectionError, True),
        (translate_openai_error,
         openai.APIResponseValidationError(
             response=_http_response(200, _OPENAI_URL, {}, {}), body={}
         ),
         engine_errors.ProviderResponseError, False),
        (translate_openai_error, httpx2.ReadError("connection reset", request=_REQUEST),
         engine_errors.ProviderConnectionError, True),
        (translate_anthropic_error, TimeoutError(), engine_errors.ProviderTimeoutError, True),
        (translate_anthropic_error, ValueError("something odd"),
         engine_errors.UnexpectedProviderError, False),
        (translate_openai_error, KeyError("choices"), engine_errors.UnexpectedProviderError, False),
    ],
)
def test_errors_without_a_status_are_still_translated(translate, error, expected, retryable):
    translated = translate(error)
    assert type(translated) is expected
    assert translated.retryable is retryable
    assert type(error).__name__ in translated.provider_message


def test_engine_errors_pass_through_unchanged():
    original = engine_errors.RateLimitError("openai")
    assert translate_openai_error(original) is original
    assert translate_anthropic_error(original) is original


def test_parse_retry_after_formats():
    assert parse_retry_after({"retry-after-ms": "1500"}) == 1.5
    assert parse_retry_after({"retry-after": "7"}) == 7.0
    future = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    assert 25 <= parse_retry_after({"retry-after": future}) <= 30
    assert parse_retry_after({"retry-after": "soon"}) is None
    assert parse_retry_after({"retry-after": "-3"}) is None
    assert parse_retry_after({}) is None
    assert parse_retry_after(None) is None


# ---------------------------------------------------------------------------- adapters
def _request(provider: str) -> ModelRequest:
    return ModelRequest(
        provider_name=provider, model_name="m", task_prompt="hi", max_tokens=10,
        access_token="user-key" if provider == "openai" else None,
    )


@pytest.mark.asyncio
async def test_anthropic_adapter_translates_sdk_errors_and_keeps_cause():
    adapter = AnthropicAdapter("test-key")
    sdk_error = anthropic_error(529, "overloaded_error", headers={"retry-after": "4"})
    adapter.client.messages.create = AsyncMock(side_effect=sdk_error)

    with pytest.raises(engine_errors.ProviderOverloadedError) as caught:
        await adapter.generate_response(_request("anthropic"))

    assert caught.value.__cause__ is sdk_error
    assert caught.value.retry_after == 4.0
    await adapter.close()


@pytest.mark.asyncio
async def test_openai_adapter_never_leaks_raw_exceptions():
    adapter = openai_adapter_with_user_key()
    adapter.client.chat.completions.create = AsyncMock(side_effect=RuntimeError("bug"))

    with pytest.raises(engine_errors.UnexpectedProviderError):
        await adapter.generate_response(_request("openai"))
    await adapter.close()


@pytest.mark.asyncio
async def test_openai_adapter_rejects_response_without_choices():
    adapter = openai_adapter_with_user_key()
    adapter.client.chat.completions.create = AsyncMock(
        return_value=SimpleNamespace(model="m", choices=[], usage=None)
    )
    with pytest.raises(engine_errors.ProviderResponseError):
        await adapter.generate_response(_request("openai"))
    await adapter.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("finish_reason", "stop_reason"),
    [("stop", "end_turn"), ("length", "max_tokens"), ("content_filter", "refusal"),
     ("tool_calls", "tool_use"), ("function_call", "tool_use"), ("brand_new", "other")],
)
async def test_openai_finish_reasons_are_normalized(finish_reason, stop_reason):
    adapter = openai_adapter_with_user_key()
    adapter.client.chat.completions.create = AsyncMock(return_value=SimpleNamespace(
        model="m",
        choices=[
            SimpleNamespace(message=SimpleNamespace(content="x"), finish_reason=finish_reason)
        ],
        usage=None,
    ))
    response = await adapter.generate_response(_request("openai"))
    assert response.stop_reason == stop_reason
    assert response.finish_reason == finish_reason
    await adapter.close()


@pytest.mark.asyncio
async def test_an_openai_refusal_is_reported_as_a_refusal_with_its_text():
    # OpenAI refuses with finish_reason "stop", no content and the reason in message.refusal.
    adapter = openai_adapter_with_user_key()
    adapter.client.chat.completions.create = AsyncMock(return_value=SimpleNamespace(
        model="m",
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=None, refusal="I can't help with that."),
                finish_reason="stop",
            )
        ],
        usage=None,
    ))
    response = await adapter.generate_response(_request("openai"))
    await adapter.close()

    assert response.stop_reason == "refusal"
    assert response.task_output == "I can't help with that."
    with pytest.raises(engine_errors.ContentRefusedError):  # the harness rejects it
        DefaultHarness(provider_registry=ProviderRegistry()).response_check(
            _request("openai"), response
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider_reason", "stop_reason"),
    [("end_turn", "end_turn"), ("max_tokens", "max_tokens"),
     ("model_context_window_exceeded", "context_window_exceeded"), ("refusal", "refusal"),
     ("tool_use", "tool_use"), ("pause_turn", "pause_turn"), ("brand_new", "other")],
)
async def test_anthropic_stop_reasons_are_normalized(provider_reason, stop_reason):
    adapter = AnthropicAdapter("test-key")
    adapter.client.messages.create = AsyncMock(return_value=SimpleNamespace(
        model="m", content=[SimpleNamespace(type="text", text="x")],
        usage=SimpleNamespace(input_tokens=1, output_tokens=1), stop_reason=provider_reason,
    ))
    response = await adapter.generate_response(_request("anthropic"))
    assert response.stop_reason == stop_reason
    await adapter.close()


# ---------------------------------------------------------------------- harness policy
_SNAPSHOT = AgentSnapshot(
    name="a", provider="openai", model="gpt-4o", config={"max_tokens": 100}, owner_id=1
)


def _harness_returning(response: ModelResponse, **kwargs) -> tuple[DefaultHarness, AsyncMock]:
    adapter = AsyncMock(spec=BaseAdapter)
    adapter.generate_response = AsyncMock(return_value=response)
    registry = ProviderRegistry()
    registry.register_provider("openai", adapter)
    return DefaultHarness(provider_registry=registry, **kwargs), adapter


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stop_reason", "expected"),
    [("max_tokens", engine_errors.OutputTruncatedError),
     ("context_window_exceeded", engine_errors.ContextWindowExhaustedError),
     ("refusal", engine_errors.ContentRefusedError),
     ("tool_use", engine_errors.IncompleteResponseError),
     ("pause_turn", engine_errors.IncompleteResponseError)],
)
async def test_harness_raises_for_unusable_stop_reasons(stop_reason, expected):
    harness, _ = _harness_returning(ModelResponse(
        model_name="gpt-4o", task_output="partial", stop_reason=stop_reason,
        provider_request_id="req_1",
    ))
    with pytest.raises(expected) as caught:
        await harness.execute("go", ExecutionContext(execution_id=1), _SNAPSHOT)
    assert type(caught.value) is expected
    assert caught.value.partial_output == "partial"
    assert caught.value.response is not None and caught.value.response.task_output == "partial"
    assert caught.value.stop_reason == stop_reason
    assert caught.value.provider_request_id == "req_1"


@pytest.mark.asyncio
@pytest.mark.parametrize("stop_reason", ["end_turn", "stop_sequence", "other", None])
async def test_harness_accepts_complete_responses(stop_reason):
    harness, _ = _harness_returning(
        ModelResponse(model_name="gpt-4o", task_output="done", stop_reason=stop_reason)
    )
    response, context = await harness.execute("go", ExecutionContext(execution_id=1), _SNAPSHOT)
    assert response.task_output == "done"
    assert len(context.conversation_history) == 1


@pytest.mark.asyncio
async def test_harness_preflight_rejects_requests_that_cannot_fit_without_calling_provider():
    harness, adapter = _harness_returning(
        ModelResponse(model_name="gpt-4o", task_output="unused"),
        model_catalog={(1, "openai", "gpt-4o", "api"): ModelInfo(
            provider_name="openai", model_name="gpt-4o", context_window=1_000
        )},
    )
    with pytest.raises(engine_errors.ContextBudgetExceededError) as caught:
        await harness.execute("x" * 4_000, ExecutionContext(execution_id=1), _SNAPSHOT)
    assert caught.value.estimated_input_tokens == 1_000
    assert caught.value.max_tokens == 100
    adapter.generate_response.assert_not_awaited()


# ------------------------------------------------------------------------- HTTP mapping
@pytest.fixture
def error_app():
    app = FastAPI()
    register_exception_handlers(app)
    raised: dict[str, Exception] = {}

    @app.get("/boom")
    async def boom():
        raise raised["error"]

    return app, raised


HTTP_CASES = [
    # exception, status, code, Retry-After header
    (engine_errors.RateLimitError("anthropic", retry_after=19.2, provider_request_id="req_1"),
     429, "provider_rate_limited", "20"),
    (engine_errors.ProviderOverloadedError("anthropic", retry_after=5),
     503, "provider_unavailable", "5"),
    (engine_errors.ProviderServerError("openai"), 503, "provider_unavailable", None),
    (engine_errors.ProviderConflictError("openai"), 503, "provider_unavailable", None),
    (engine_errors.ProviderBillingError("openai"), 503, "provider_quota_exhausted", None),
    # A quota error with a retry hint (OpenAI's 429 insufficient_quota): retrying cannot help,
    # so no Retry-After.
    (engine_errors.ProviderQuotaExceededError("openai", retry_after=20),
     503, "provider_quota_exhausted", None),
    (engine_errors.ProviderSpendLimitError("anthropic"), 503, "provider_quota_exhausted", None),
    (engine_errors.ProviderAuthenticationError("openai"), 502, "provider_auth_failed", None),
    (engine_errors.ProviderPermissionError("openai"), 502, "provider_auth_failed", None),
    (engine_errors.ContextLengthExceededError("openai"), 422, "context_length_exceeded", None),
    (engine_errors.ContextBudgetExceededError(
        model_name="m", estimated_input_tokens=9, max_tokens=9, context_window=10),
     422, "context_length_exceeded", None),
    (engine_errors.ProviderInvalidRequestError("openai"), 422, "provider_rejected_request", None),
    (engine_errors.ProviderModelNotFoundError("openai"), 422, "provider_rejected_request", None),
    (engine_errors.ProviderPayloadTooLargeError("anthropic"), 413, "payload_too_large", None),
    (engine_errors.ProviderTimeoutError("openai"), 504, "provider_timeout", None),
    (engine_errors.ProviderGatewayTimeoutError("anthropic"), 504, "provider_timeout", None),
    (engine_errors.ProviderConnectionError("openai"), 502, "bad_gateway", None),
    (engine_errors.ProviderResponseError("openai"), 502, "bad_gateway", None),
    (engine_errors.UnexpectedProviderError("openai"), 502, "bad_gateway", None),
    (engine_errors.ProviderNotRegisteredError("openai"), 503, "provider_unavailable", None),
    (engine_errors.ProviderApiKeyMissingError("openai"), 503, "provider_unavailable", None),
    (engine_errors.UnsupportedParameterError("bad param"), 422, "unprocessable", None),
    (engine_errors.ModelNotInCatalogError("p", "m"), 422, "unprocessable", None),
    (engine_errors.OutputTruncatedError("openai", "gpt-4o", stop_reason="max_tokens"),
     422, "output_truncated", None),
    (engine_errors.ContextWindowExhaustedError("anthropic", "c", stop_reason="x"),
     422, "context_length_exceeded", None),
    (engine_errors.ContentRefusedError("anthropic", "c"), 422, "content_refused", None),
    (engine_errors.IncompleteResponseError("openai", "gpt-4o", stop_reason="tool_use"),
     422, "incomplete_response", None),
    (ModelNotFoundError("p", "m"), 422, "unprocessable", None),
    (engine_errors.ProviderCleanupError([("openai", RuntimeError())]), 500, "internal_error", None),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("error", "status", "code", "retry_after"), HTTP_CASES)
async def test_engine_errors_map_to_http_responses(error_app, error, status, code, retry_after):
    app, raised = error_app
    raised["error"] = error
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/boom")

    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert response.headers.get("retry-after") == retry_after


@pytest.mark.asyncio
async def test_provider_details_are_exposed_but_raw_upstream_text_is_not(error_app):
    app, raised = error_app
    raised["error"] = engine_errors.RateLimitError(
        "anthropic",
        provider_request_id="req_123",
        retry_after=20.0,
        provider_message="org-secret-id is over its limit",
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/boom")

    assert "org-secret-id" not in response.text
    assert response.json()["error"]["details"] == {
        "provider": "anthropic",
        "provider_request_id": "req_123",
        "retryable": True,
        "retry_after": 20.0,
    }
