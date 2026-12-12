from fastapi import APIRouter, Response, status

from app.api.deps import (
    AgentServiceDep,
    AuthContextDep,
    AuthServiceDep,
    CurrentUser,
    PaginationDep,
    TaskServiceDep,
    UserServiceDep,
)
from app.api.responses import CONFLICT, UNAUTHORIZED, VALIDATION
from app.schemas.agent import AgentRead
from app.schemas.auth import ChangePasswordRequest
from app.schemas.common import Page
from app.schemas.task import TaskRead
from app.schemas.user import UserRead, UserUpdate

router = APIRouter(prefix="/users", tags=["Users"], responses=UNAUTHORIZED)


@router.get("/me", response_model=UserRead, summary="Get the current user's profile")
async def get_me(user: CurrentUser) -> UserRead:
    return UserRead.model_validate(user)


@router.patch(
    "/me",
    response_model=UserRead,
    summary="Update the current user's profile",
    responses={**CONFLICT, **VALIDATION},
)
async def update_me(payload: UserUpdate, user: CurrentUser, service: UserServiceDep) -> UserRead:
    return UserRead.model_validate(await service.update_profile(user, payload))


@router.delete(
    "/me",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete the current account (and all of its agents and tasks)",
)
async def delete_me(user: CurrentUser, service: UserServiceDep) -> Response:
    await service.delete_account(user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me/tasks", response_model=Page[TaskRead], summary="List the current user's tasks")
async def list_my_tasks(
    user: CurrentUser, params: PaginationDep, service: TaskServiceDep
) -> Page[TaskRead]:
    items, total = await service.list(user, params)
    return Page[TaskRead].build(items, total, params)


@router.get("/me/agents", response_model=Page[AgentRead], summary="List the current user's agents")
async def list_my_agents(
    user: CurrentUser, params: PaginationDep, service: AgentServiceDep
) -> Page[AgentRead]:
    items, total = await service.list(user, params)
    return Page[AgentRead].build(items, total, params)


@router.post(
    "/me/password",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Authentication"],
    summary="Change password (invalidates all existing tokens; log in again afterwards)",
    responses=VALIDATION,
)
async def change_password(
    payload: ChangePasswordRequest, ctx: AuthContextDep, auth: AuthServiceDep
) -> Response:
    await auth.change_password(ctx.user, payload)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
