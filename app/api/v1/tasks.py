from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status

from app.api.deps import CurrentUser, PaginationDep, TaskServiceDep
from app.api.responses import CONFLICT, NOT_FOUND, UNAUTHORIZED, VALIDATION
from app.models.enums import TaskStatus
from app.schemas.common import Page
from app.schemas.task import TaskCreate, TaskRead, TaskUpdate

router = APIRouter(prefix="/tasks", tags=["Tasks"], responses=UNAUTHORIZED)

TaskId = Annotated[int, Path(ge=1, le=2_147_483_647, description="Task ID")]


@router.post(
    "",
    response_model=TaskRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a task (run it with POST /tasks/{task_id}/executions)",
    responses={**NOT_FOUND, **VALIDATION},
)
async def create_task(payload: TaskCreate, user: CurrentUser, service: TaskServiceDep) -> TaskRead:
    return TaskRead.model_validate(await service.create(user, payload))


@router.get("", response_model=Page[TaskRead], summary="List the current user's tasks")
async def list_tasks(
    user: CurrentUser,
    params: PaginationDep,
    service: TaskServiceDep,
    status_filter: Annotated[
        TaskStatus | None, Query(alias="status", description="Filter by task status.")
    ] = None,
    agent_id: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
) -> Page[TaskRead]:
    items, total = await service.list(
        user,
        params,
        status=status_filter.value if status_filter else None,
        agent_id=agent_id,
    )
    return Page[TaskRead].build(items, total, params)


@router.get("/{task_id}", response_model=TaskRead, summary="Get a task", responses=NOT_FOUND)
async def get_task(task_id: TaskId, user: CurrentUser, service: TaskServiceDep) -> TaskRead:
    return TaskRead.model_validate(await service.get_owned(user, task_id))


@router.patch(
    "/{task_id}",
    response_model=TaskRead,
    summary="Update a task",
    responses={**NOT_FOUND, **VALIDATION},
)
async def update_task(
    task_id: TaskId, payload: TaskUpdate, user: CurrentUser, service: TaskServiceDep
) -> TaskRead:
    return TaskRead.model_validate(await service.update(user, task_id, payload))


@router.delete(
    "/{task_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a task",
    description="Refused with `409` while the task has an execution queued or running.",
    responses={**NOT_FOUND, **CONFLICT},
)
async def delete_task(task_id: TaskId, user: CurrentUser, service: TaskServiceDep) -> Response:
    await service.delete(user, task_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


