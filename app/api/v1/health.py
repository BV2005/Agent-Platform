import logging

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text

from app.api.deps import SessionDep
from app.core.config import get_settings
from app.core.exceptions import ServiceUnavailableError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health", tags=["Health"])


class HealthResponse(BaseModel):
    status: str
    version: str
    environment: str


@router.get("", response_model=HealthResponse, summary="Liveness probe")
async def health() -> HealthResponse:
    settings = get_settings()
    return HealthResponse(
        status="ok", version=settings.app_version, environment=settings.environment
    )


@router.get(
    "/ready", response_model=HealthResponse, summary="Readiness probe (checks the database)"
)
async def ready(session: SessionDep) -> HealthResponse:
    try:
        await session.execute(text("SELECT 1"))
    except Exception as exc:
        logger.error("readiness check failed", exc_info=exc)
        raise ServiceUnavailableError("Database is unavailable.") from exc
    settings = get_settings()
    return HealthResponse(
        status="ok", version=settings.app_version, environment=settings.environment
    )
