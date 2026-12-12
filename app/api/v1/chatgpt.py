from __future__ import annotations

from fastapi import APIRouter, Request, Response, status

from app.api.deps import ChatGPTServiceDep, CurrentUser
from app.api.responses import UNAUTHORIZED
from app.core.exceptions import ServiceUnavailableError
from app.schemas.chatgpt import ChatGPTStatus, SignInAttempt, SignInStart
from app.services.chatgpt_signin import ChatGPTSignInManager

router = APIRouter(prefix="/chatgpt", tags=["ChatGPT sign-in"], responses=UNAUTHORIZED)


def _manager(request: Request) -> ChatGPTSignInManager:
    manager: ChatGPTSignInManager | None = getattr(request.app.state, "chatgpt_signin", None)
    if manager is None:
        raise ServiceUnavailableError("Sign in with ChatGPT is not available right now.")
    return manager


@router.get(
    "",
    response_model=ChatGPTStatus,
    summary="Your Sign in with ChatGPT status",
    description="Whether you are signed in with ChatGPT, and how your latest attempt went.",
)
async def chatgpt_status(
    user: CurrentUser, service: ChatGPTServiceDep, request: Request
) -> ChatGPTStatus:
    connection = await service.connection(user.id)
    manager: ChatGPTSignInManager | None = getattr(request.app.state, "chatgpt_signin", None)
    state, message = manager.attempt_state(user.id) if manager is not None else ("idle", None)
    connected = connection is not None and connection.access_token is not None
    return ChatGPTStatus(
        available=service.available,
        connected=connected,
        needs_sign_in=connection is not None and not connected,
        account_email=connection.account_email if connection is not None else None,
        sign_in=SignInAttempt(state=state, message=message),  # type: ignore[arg-type]
    )


@router.post(
    "/sign-in",
    response_model=SignInStart,
    summary="Start signing in with ChatGPT",
    description=(
        "Returns OpenAI's sign-in URL to open in a browser on this machine. OpenAI sends the "
        "browser back to a temporary listener on 127.0.0.1, so the browser and this server "
        "must run on the same computer. Poll `GET /chatgpt` for the result."
    ),
)
async def start_sign_in(user: CurrentUser, request: Request) -> SignInStart:
    return SignInStart(authorize_url=await _manager(request).start(user.id))


@router.delete(
    "",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Disconnect ChatGPT",
    description=(
        "Deletes your ChatGPT tokens from this server. To also remove this app from your "
        "account, do it in ChatGPT's settings: OpenAI has no way to revoke them from here."
    ),
)
async def disconnect(user: CurrentUser, service: ChatGPTServiceDep) -> Response:
    await service.disconnect(user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
