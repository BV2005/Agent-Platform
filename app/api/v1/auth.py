from fastapi import APIRouter, Response, status

from app.api.deps import AuthContextDep, AuthServiceDep
from app.api.responses import CONFLICT, UNAUTHORIZED, VALIDATION
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse
from app.schemas.user import UserRead

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user",
    responses={**CONFLICT, **VALIDATION},
)
async def register(payload: RegisterRequest, auth: AuthServiceDep) -> UserRead:
    return UserRead.model_validate(await auth.register(payload))


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Authenticate and receive a JWT access token",
    responses={**UNAUTHORIZED, **VALIDATION},
)
async def login(payload: LoginRequest, auth: AuthServiceDep) -> TokenResponse:
    return await auth.login(payload)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Invalidate the current access token",
    responses=UNAUTHORIZED,
)
async def logout(ctx: AuthContextDep, auth: AuthServiceDep) -> Response:
    await auth.logout(ctx.claims)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
