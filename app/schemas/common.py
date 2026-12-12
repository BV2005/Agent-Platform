"""Schemas shared across the API: pagination and the error envelope."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Generic, TypeVar

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


@dataclass
class PaginationParams:
    """Reusable limit/offset query parameters (use as ``Annotated[..., Depends()]``)."""

    limit: Annotated[int, Query(ge=1, le=100, description="Page size (1-100).")] = 20
    offset: Annotated[int, Query(ge=0, description="Number of items to skip.")] = 0


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int = Field(description="Total number of matching items across all pages.")
    limit: int
    offset: int

    @classmethod
    def build(cls, items: Sequence[Any], total: int, params: PaginationParams) -> Page[T]:
        return cls(items=list(items), total=total, limit=params.limit, offset=params.offset)


class ErrorBody(BaseModel):
    code: str = Field(examples=["not_found"])
    message: str
    details: Any | None = None
    request_id: str | None = None


class ErrorResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "error": {
                    "code": "not_found",
                    "message": "Task not found.",
                    "details": None,
                    "request_id": "3f6c1b2a9d4e4c1c8a1f0d5b7e9a2c44",
                }
            }
        }
    )

    error: ErrorBody
