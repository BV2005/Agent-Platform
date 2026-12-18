"""Connecting a provider: list providers, save your own API key, sign in with ChatGPT,
refresh your models, disconnect."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status

from app.api.deps import ConnectionServiceDep, CurrentUser, ModelCatalogServiceDep
from app.api.responses import CONFLICT, UNAUTHORIZED, VALIDATION
from app.core.exceptions import ServiceUnavailableError
from app.schemas.connection import (
    ApiKeyConnect,
    ConnectableProvider,
    ProviderStatus,
    SignInAttempt,
    SignInStart,
)
from app.schemas.model import SyncResult
from app.services.chatgpt_signin import ChatGPTSignInManager

router = APIRouter(prefix="/providers", tags=["Providers"], responses=UNAUTHORIZED)


def _manager(request: Request) -> ChatGPTSignInManager | None:
    return getattr(request.app.state, "chatgpt_signin", None)


def _attempt(request: Request, user_id: int) -> SignInAttempt:
    manager = _manager(request)
    state, message = manager.attempt_state(user_id) if manager is not None else ("idle", None)
    return SignInAttempt(state=state, message=message)  # type: ignore[arg-type]


async def _status(
    request: Request, user: CurrentUser, connections: ConnectionServiceDep, name: str
) -> ProviderStatus:
    statuses = await connections.status(user, _attempt(request, user.id))
    return next(status for status in statuses if status.name == name)


@router.get(
    "",
    response_model=list[ProviderStatus],
    summary="Providers and your connection to each",
    description="Poll it while a ChatGPT sign-in is pending (sign_in.state is pending).",
)
async def list_providers(
    request: Request, user: CurrentUser, connections: ConnectionServiceDep
) -> list[ProviderStatus]:
    return await connections.status(user, _attempt(request, user.id))


@router.put(
    "/{provider}/api-key",
    response_model=ProviderStatus,
    summary="Connect with your own API key",
    description=(
        "Checks the key with the provider, saves it encrypted (replacing a ChatGPT sign-in) "
        "and retrieves your models. The key is never returned; only its last 4 characters."
    ),
    responses={**VALIDATION, **CONFLICT},
)
async def connect_api_key(
    provider: ConnectableProvider,
    payload: ApiKeyConnect,
    request: Request,
    user: CurrentUser,
    connections: ConnectionServiceDep,
    catalog: ModelCatalogServiceDep,
) -> ProviderStatus:
    await connections.save_api_key(user, payload.value())
    await catalog.sync(user, provider)
    return await _status(request, user, connections, provider)


@router.post(
    "/{provider}/sign-in",
    response_model=SignInStart,
    summary="Start signing in with ChatGPT",
    description=(
        "Returns OpenAI's sign-in URL to open in a browser on this machine. OpenAI sends the "
        "browser back to a temporary listener on 127.0.0.1, so the browser and this server "
        "must run on the same computer. When it completes, the sign-in replaces a saved API "
        "key and your plan's models are retrieved. Poll `GET /providers` for the result."
    ),
)
async def start_sign_in(
    provider: ConnectableProvider, request: Request, user: CurrentUser
) -> SignInStart:
    manager = _manager(request)
    if manager is None:
        raise ServiceUnavailableError("Sign in with ChatGPT is not available right now.")
    return SignInStart(authorize_url=await manager.start(user.id))


@router.post(
    "/{provider}/sync",
    response_model=SyncResult,
    summary="Retrieve your models again",
    description=(
        "Lists the models your connection can use and adds new ones. Models already in your "
        "catalog get fresh details; parameter rules you set are kept."
    ),
    responses={**VALIDATION, **CONFLICT},
)
async def sync_models(
    provider: ConnectableProvider, user: CurrentUser, catalog: ModelCatalogServiceDep
) -> SyncResult:
    return await catalog.sync(user, provider)


@router.delete(
    "/{provider}/connection",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Disconnect",
    description=(
        "Deletes your saved API key and ChatGPT tokens from this server. Your models from this "
        "connection are hidden, and agents using them stop working until you connect again."
    ),
)
async def disconnect(
    provider: ConnectableProvider, user: CurrentUser, connections: ConnectionServiceDep
) -> Response:
    await connections.disconnect(user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
