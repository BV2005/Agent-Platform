from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status

from app.api.deps import AgentServiceDep, CurrentUser, PaginationDep
from app.api.responses import CONFLICT, NOT_FOUND, UNAUTHORIZED, VALIDATION
from app.models.enums import TaskStatus
from app.schemas.agent import (
    AgentCreate,
    AgentOutputRead,
    AgentRead,
    AgentStatusRead,
    AgentUpdate,
)
from app.schemas.common import Page
from app.schemas.task import TaskRead

router = APIRouter(prefix="/agents", tags=["Agents"], responses=UNAUTHORIZED)

AgentId = Annotated[int, Path(ge=1, le=2_147_483_647, description="Agent ID")]


@router.post(
    "",
    response_model=AgentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create an agent configuration",
    responses=VALIDATION,
)
async def create_agent(
    payload: AgentCreate, user: CurrentUser, service: AgentServiceDep
) -> AgentRead:
    return AgentRead.model_validate(await service.create(user, payload))


@router.get("", response_model=Page[AgentRead], summary="List the current user's agents")
async def list_agents(
    user: CurrentUser, params: PaginationDep, service: AgentServiceDep
) -> Page[AgentRead]:
    items, total = await service.list(user, params)
    return Page[AgentRead].build(items, total, params)


@router.get("/{agent_id}", response_model=AgentRead, summary="Get an agent", responses=NOT_FOUND)
async def get_agent(agent_id: AgentId, user: CurrentUser, service: AgentServiceDep) -> AgentRead:
    return AgentRead.model_validate(await service.get_owned(user, agent_id))


@router.patch(
    "/{agent_id}",
    response_model=AgentRead,
    summary="Update an agent configuration",
    description="Send `expected_updated_at` (the agent's `updated_at` as you last read it) to "
    "avoid overwriting a newer version: if the agent has changed since, the update is refused "
    "with `409`.",
    responses={**NOT_FOUND, **CONFLICT, **VALIDATION},
)
async def update_agent(
    agent_id: AgentId, payload: AgentUpdate, user: CurrentUser, service: AgentServiceDep
) -> AgentRead:
    return AgentRead.model_validate(await service.update(user, agent_id, payload))


@router.delete(
    "/{agent_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an agent and its executions (its tasks are kept and un-assigned)",
    description="Refused with `409` while one of the agent's executions is queued or running.",
    responses={**NOT_FOUND, **CONFLICT},
)
async def delete_agent(agent_id: AgentId, user: CurrentUser, service: AgentServiceDep) -> Response:
    await service.delete(user, agent_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{agent_id}/status",
    response_model=AgentStatusRead,
    summary="Get agent execution status (future-facing contract)",
    description="Agent-level status is not tracked, so this always reports `unavailable`. "
    "Execution status lives on executions: `GET /executions/{execution_id}`.",
    responses=NOT_FOUND,
)
async def get_agent_status(
    agent_id: AgentId, user: CurrentUser, service: AgentServiceDep
) -> AgentStatusRead:
    return await service.get_status(user, agent_id)


@router.get(
    "/{agent_id}/output",
    response_model=AgentOutputRead,
    summary="Get agent output (future-facing contract)",
    description="Agent-level output is not tracked, so none is returned here. Each run's output "
    "is stored on its execution: `GET /executions/{execution_id}`.",
    responses=NOT_FOUND,
)
async def get_agent_output(
    agent_id: AgentId, user: CurrentUser, service: AgentServiceDep
) -> AgentOutputRead:
    return await service.get_output(user, agent_id)


@router.get(
    "/{agent_id}/tasks",
    response_model=Page[TaskRead],
    summary="List tasks associated with an agent",
    responses=NOT_FOUND,
)
async def list_agent_tasks(
    agent_id: AgentId,
    user: CurrentUser,
    params: PaginationDep,
    service: AgentServiceDep,
    status_filter: Annotated[
        TaskStatus | None, Query(alias="status", description="Filter by task status.")
    ] = None,
) -> Page[TaskRead]:
    items, total = await service.list_tasks(
        user, agent_id, params, status_filter.value if status_filter else None
    )
    return Page[TaskRead].build(items, total, params)
