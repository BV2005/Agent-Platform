"""FastAPI dependencies: sessions, services, pagination and authentication."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AuthenticationError
from app.core.token_crypto import get_token_cipher
from app.db.session import get_session
from app.engine.providers.registry import ProviderRegistry
from app.integrations.chatgpt_oauth import ChatGPTOAuthClient
from app.models.user import User
from app.schemas.common import PaginationParams
from app.services.agent import AgentService
from app.services.auth import AuthContext, AuthService
from app.services.chatgpt import ChatGPTService
from app.services.execution import ExecutionService
from app.services.model_catalog import ModelCatalogService
from app.services.provider_connection import ProviderConnectionService
from app.services.task import TaskService
from app.services.user import UserService

SessionDep = Annotated[AsyncSession, Depends(get_session)]

# Every dependency here is ``async def`` on purpose. FastAPI runs plain ``def`` dependencies
# (and dataclasses used as ``Depends()``) in Starlette's shared thread pool, so a request would
# need a free pool thread just to build its service - and a burst of slow work in that pool
# (e.g. password hashing) would then stall every request.


async def get_pagination(
    limit: Annotated[int, Query(ge=1, le=100, description="Page size (1-100).")] = 20,
    offset: Annotated[int, Query(ge=0, description="Number of items to skip.")] = 0,
) -> PaginationParams:
    return PaginationParams(limit=limit, offset=offset)


PaginationDep = Annotated[PaginationParams, Depends(get_pagination)]

# auto_error=False so a missing/foreign Authorization header yields *our* 401 envelope.
bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="BearerAuth",
    description="JWT access token returned by POST /api/v1/auth/login.",
)


async def get_auth_service(session: SessionDep) -> AuthService:
    return AuthService(session)


async def get_user_service(session: SessionDep) -> UserService:
    return UserService(session)


async def get_agent_service(session: SessionDep) -> AgentService:
    return AgentService(session)


async def get_task_service(session: SessionDep) -> TaskService:
    return TaskService(session)


async def get_execution_service(session: SessionDep, request: Request) -> ExecutionService:
    # The queues are created once in the app lifespan; the session is this request's.
    return ExecutionService(
        session,
        request.app.state.ready_queue,
        request.app.state.outcome_queue,
        chatgpt_oauth=getattr(request.app.state, "chatgpt_oauth", None),
    )


async def get_model_catalog_service(
    session: SessionDep, request: Request
) -> ModelCatalogService:
    # Providers with credentials were registered once in the app lifespan.
    registry: ProviderRegistry | None = getattr(request.app.state, "provider_registry", None)
    return ModelCatalogService(
        session,
        registry,
        connections=_connection_service(session, request),
        chatgpt=_chatgpt_service(session, request),
    )


def _connection_service(session: AsyncSession, request: Request) -> ProviderConnectionService:
    registry: ProviderRegistry | None = getattr(request.app.state, "provider_registry", None)
    return ProviderConnectionService(session, registry=registry, cipher=get_token_cipher())


async def get_connection_service(
    session: SessionDep, request: Request
) -> ProviderConnectionService:
    return _connection_service(session, request)


def _chatgpt_service(session: AsyncSession, request: Request) -> ChatGPTService:
    # One OAuth client for the app (created in the lifespan); a stand-in outside it.
    oauth = getattr(request.app.state, "chatgpt_oauth", None) or ChatGPTOAuthClient()
    return ChatGPTService(session, oauth=oauth, cipher=get_token_cipher())


async def get_chatgpt_service(session: SessionDep, request: Request) -> ChatGPTService:
    return _chatgpt_service(session, request)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]
ModelCatalogServiceDep = Annotated[ModelCatalogService, Depends(get_model_catalog_service)]
ChatGPTServiceDep = Annotated[ChatGPTService, Depends(get_chatgpt_service)]
ConnectionServiceDep = Annotated[ProviderConnectionService, Depends(get_connection_service)]
ExecutionServiceDep = Annotated[ExecutionService, Depends(get_execution_service)]
UserServiceDep = Annotated[UserService, Depends(get_user_service)]
AgentServiceDep = Annotated[AgentService, Depends(get_agent_service)]
TaskServiceDep = Annotated[TaskService, Depends(get_task_service)]


async def get_auth_context(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    auth_service: AuthServiceDep,
) -> AuthContext:
    if credentials is None:
        raise AuthenticationError("Not authenticated.")
    return await auth_service.authenticate(credentials.credentials)


async def get_current_user(ctx: Annotated[AuthContext, Depends(get_auth_context)]) -> User:
    """The reusable 'who is calling?' dependency. Identity comes only from the verified JWT."""
    return ctx.user


AuthContextDep = Annotated[AuthContext, Depends(get_auth_context)]
CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_provider_registry(request: Request) -> ProviderRegistry:
    return request.app.state.provider_registry
