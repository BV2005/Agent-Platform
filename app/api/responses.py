"""Reusable OpenAPI response documentation."""

from typing import Any

from app.schemas.common import ErrorResponse

UNAUTHORIZED: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "Missing, invalid, expired or revoked token."}
}
NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse, "description": "Resource not found (or not owned by the caller)."}
}
CONFLICT: dict[int | str, dict[str, Any]] = {
    409: {"model": ErrorResponse, "description": "Conflict with existing data."}
}
TOO_MANY_REQUESTS: dict[int | str, dict[str, Any]] = {
    429: {"model": ErrorResponse, "description": "Too many requests or active items at once."}
}
VALIDATION: dict[int | str, dict[str, Any]] = {
    422: {"model": ErrorResponse, "description": "Request validation failed."}
}
