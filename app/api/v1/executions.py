"""Execution endpoints. Every route requires a token and only sees the caller's own tasks."""

from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from app.api.deps import CurrentUser, ExecutionServiceDep, PaginationDep
from app.api.responses import CONFLICT, NOT_FOUND, TOO_MANY_REQUESTS, UNAUTHORIZED, VALIDATION
from app.models.enums import ExecutionStatus
from app.schemas.execution import ExecutionCreate, ExecutionPage, ExecutionRead

router = APIRouter(tags=["Executions"], responses=UNAUTHORIZED)

TaskId = Annotated[int, Path(ge=1, le=2_147_483_647, description="Task ID")]
ExecutionId = Annotated[int, Path(ge=1, le=2_147_483_647, description="Execution ID")]


@router.post(
    "/tasks/{task_id}/executions",
    response_model=ExecutionRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create an execution of a task (queued to run with the task's agent)",
    description="`409` when the task already has an execution queued or running, or has no "
    "agent assigned. `429` when the caller already has the maximum number of executions "
    "queued or running (`MAX_ACTIVE_EXECUTIONS_PER_USER`).",
    responses={**NOT_FOUND, **CONFLICT, **TOO_MANY_REQUESTS, **VALIDATION},
)
async def create_execution(
    task_id: TaskId, payload: ExecutionCreate, user: CurrentUser, service: ExecutionServiceDep
) -> ExecutionRead:
    execution = await service.create_execution(
        user=user, task_id=task_id, execution_input=payload.input_prompt
    )
    return ExecutionRead.model_validate(execution)


@router.get(
    "/executions",
    response_model=ExecutionPage,
    summary="List the caller's executions across all tasks (newest first, summaries)",
    description="Summaries leave out the prompt, output and context; get one execution for "
    "those. `status` may be repeated to match any of several statuses.",
    responses=VALIDATION,
)
async def list_all_executions(
    user: CurrentUser,
    service: ExecutionServiceDep,
    pagination: PaginationDep,
    statuses: Annotated[
        list[ExecutionStatus] | None,
        Query(alias="status", description="Only executions in these statuses."),
    ] = None,
) -> ExecutionPage:
    return await service.list_all_executions(user, pagination, statuses)


@router.get(
    "/tasks/{task_id}/executions",
    response_model=ExecutionPage,
    summary="List a task's executions (newest first, summaries)",
    description="Summaries leave out the prompt, output and context; get one execution for "
    "those.",
    responses={**NOT_FOUND, **VALIDATION},
)
async def list_executions(
    task_id: TaskId, user: CurrentUser, service: ExecutionServiceDep, pagination: PaginationDep
) -> ExecutionPage:
    return await service.list_executions(user, task_id, pagination)


@router.get(
    "/executions/{execution_id}",
    response_model=ExecutionRead,
    summary="Get an execution",
    responses=NOT_FOUND,
)
async def get_execution(
    execution_id: ExecutionId, user: CurrentUser, service: ExecutionServiceDep
) -> ExecutionRead:
    return ExecutionRead.model_validate(await service.get_owned_execution(user, execution_id))
