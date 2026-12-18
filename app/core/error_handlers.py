"""Centralised exception handling -> one consistent error envelope.

{"error": {"code": "...", "message": "...", "details": ..., "request_id": "..."}}
"""

from __future__ import annotations

import logging
import math
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.exceptions import AppError
from app.engine.exceptions import (
    ContentRefusedError,
    ContextBudgetExceededError,
    ContextLengthExceededError,
    ContextWindowExhaustedError,
    ChatGPTNotEligibleError,
    ChatGPTSignInRejectedError,
    ChatGPTSignInRequiredError,
    ChatGPTUnsupportedFieldError,
    ChatGPTUsageLimitError,
    EngineConfigurationError,
    EngineError,
    IncompleteResponseError,
    OutputTruncatedError,
    ProviderApiKeyMissingError,
    ProviderCredentialUnavailableError,
    ProviderNotConnectedError,
    ProviderAuthenticationError,
    ProviderConflictError,
    ProviderConnectionError,
    ProviderError,
    ProviderGatewayTimeoutError,
    ProviderInvalidRequestError,
    ProviderModelNotFoundError,
    ProviderNotRegisteredError,
    ProviderPayloadTooLargeError,
    ProviderPermissionError,
    ProviderQuotaExceededError,
    ProviderServerError,
    ProviderTimeoutError,
    RateLimitError,
)
from app.repositories.exceptions import ModelNotFoundError
from app.schemas.common import ErrorBody, ErrorResponse

logger = logging.getLogger("app.errors")

_STATUS_CODES = {
    400: "bad_request",
    401: "not_authenticated",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
}


def _envelope(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    details: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None)
    body = ErrorResponse(
        error=ErrorBody(code=code, message=message, details=details, request_id=request_id)
    )
    response_headers = dict(headers or {})
    if request_id:
        response_headers["X-Request-ID"] = request_id
    return JSONResponse(
        status_code=status_code, content=body.model_dump(mode="json"), headers=response_headers
    )


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    if exc.status_code >= 500:
        logger.error("application error", exc_info=exc)
    return _envelope(request, exc.status_code, exc.code, exc.message, exc.details, exc.headers)


async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = _STATUS_CODES.get(exc.status_code, "http_error")
    message = exc.detail if isinstance(exc.detail, str) else HTTPStatus(exc.status_code).phrase
    return _envelope(request, exc.status_code, code, message, headers=dict(exc.headers or {}))


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    details = [
        {
            "location": ".".join(str(part) for part in error["loc"]),
            "message": error["msg"],
            "type": error["type"],
        }
        for error in exc.errors()
    ]
    return _envelope(request, 422, "validation_error", "Request validation failed.", details)


async def integrity_error_handler(request: Request, exc: IntegrityError) -> JSONResponse:
    # Safety net for races (e.g. a referenced row deleted concurrently). Expected
    # conflicts are translated earlier, in the service layer, with precise messages.
    logger.warning("integrity error", exc_info=exc)
    return _envelope(
        request, 409, "conflict", "The request conflicts with the current state of the data."
    )


async def database_error_handler(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    logger.error("database error", exc_info=exc)
    return _envelope(request, 500, "database_error", "A database error occurred.")


# Engine errors -> (HTTP status, error code, public message). First matching class wins, so
# subclasses come before their parents. A ``None`` message means the exception's own message
# is client-safe (written by us, never raw provider text) and is returned as-is.
_PROVIDER_UNAVAILABLE = "The model provider is temporarily unavailable. Try again later."
_ENGINE_ERROR_RESPONSES: tuple[tuple[type[EngineError], int, str, str | None], ...] = (
    (ContextBudgetExceededError, 422, "context_length_exceeded", None),
    (ContextLengthExceededError, 422, "context_length_exceeded",
     "The input is too long for the model's context window."),
    (ContextWindowExhaustedError, 422, "context_length_exceeded", None),
    (OutputTruncatedError, 422, "output_truncated", None),
    (ContentRefusedError, 422, "content_refused", None),
    (IncompleteResponseError, 422, "incomplete_response", None),
    (ProviderNotRegisteredError, 503, "provider_unavailable",
     "The model provider is not configured on this server."),
    (ProviderApiKeyMissingError, 503, "provider_unavailable",
     "The model provider is not configured on this server."),
    (ProviderCredentialUnavailableError, 503, "provider_unavailable", None),
    (ChatGPTSignInRequiredError, 422, "chatgpt_sign_in_required", None),
    (ProviderNotConnectedError, 422, "provider_not_connected", None),
    (EngineConfigurationError, 422, "unprocessable", None),
    (ChatGPTUnsupportedFieldError, 422, "provider_rejected_request", None),
    (ChatGPTSignInRejectedError, 502, "provider_auth_failed", None),
    (ChatGPTNotEligibleError, 422, "chatgpt_not_eligible", None),
    (ChatGPTUsageLimitError, 429, "chatgpt_usage_limit", None),
    (ProviderPayloadTooLargeError, 413, "payload_too_large",
     "The request is too large for the model provider."),
    (ProviderInvalidRequestError, 422, "provider_rejected_request",
     "The model provider rejected the request."),
    (ProviderModelNotFoundError, 422, "provider_rejected_request",
     "The model provider does not recognise the configured model."),
    # The *server's* provider credentials failed - not the client's, so never a 401.
    (ProviderAuthenticationError, 502, "provider_auth_failed",
     "The server could not authenticate with the model provider."),
    (ProviderPermissionError, 502, "provider_auth_failed",
     "The server is not permitted to use this model provider resource."),
    (ProviderQuotaExceededError, 503, "provider_quota_exhausted",
     "The model provider's quota or spend limit has been reached."),
    (RateLimitError, 429, "provider_rate_limited",
     "The model provider is rate limiting requests. Try again later."),
    (ProviderTimeoutError, 504, "provider_timeout", "The model provider did not respond in time."),
    (ProviderGatewayTimeoutError, 504, "provider_timeout",
     "The model provider did not respond in time."),
    (ProviderServerError, 503, "provider_unavailable", _PROVIDER_UNAVAILABLE),
    (ProviderConflictError, 503, "provider_unavailable", _PROVIDER_UNAVAILABLE),
    (ProviderConnectionError, 502, "bad_gateway", "Could not reach the model provider."),
    (ProviderError, 502, "bad_gateway", "The model provider returned an unexpected response."),
    (EngineError, 500, "internal_error", "An unexpected error occurred."),
)


def engine_error_response(exc: EngineError) -> tuple[int, str, str | None]:
    """(HTTP status, error code, public message) for an engine error; first matching class wins."""
    for error_class, status_code, code, message in _ENGINE_ERROR_RESPONSES:
        if isinstance(exc, error_class):
            return status_code, code, message
    return 500, "internal_error", "An unexpected error occurred."


async def engine_error_handler(request: Request, exc: EngineError) -> JSONResponse:
    status_code, code, public_message = engine_error_response(exc)
    extra: dict[str, Any] = {"error_class": type(exc).__name__, "error_code": code}
    if isinstance(exc, ProviderError):
        extra.update(exc.log_fields())  # includes the raw upstream message - logs only
    logger.log(
        logging.ERROR if status_code >= 500 else logging.WARNING,
        "engine error",
        exc_info=exc if status_code == 500 else None,
        extra=extra,
    )
    headers: dict[str, str] = {}
    retry_after = getattr(exc, "retry_after", None)
    # Not for errors that retrying cannot fix (e.g. an exhausted quota): a client following
    # the header would retry forever.
    retryable = getattr(exc, "retryable", None) is not False
    if retry_after is not None and retryable and status_code in (429, 503):
        headers["Retry-After"] = str(math.ceil(retry_after))
    return _envelope(
        request, status_code, code, public_message or exc.message, exc.to_details(), headers
    )


async def model_not_found_handler(request: Request, exc: ModelNotFoundError) -> JSONResponse:
    # Safety net: services normally translate this already.
    return _envelope(request, 422, "unprocessable", str(exc))


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error(
        "unhandled exception",
        exc_info=exc,
        extra={"request_id": getattr(request.state, "request_id", None)},
    )
    return _envelope(request, 500, "internal_error", "An unexpected error occurred.")


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, app_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(EngineError, engine_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(ModelNotFoundError, model_not_found_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, validation_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(IntegrityError, integrity_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(SQLAlchemyError, database_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, unhandled_exception_handler)
