from __future__ import annotations

import logging
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.models.enums import ExecutionStatus, TaskStatus
from app.models.task import Task
from app.models.user import User
from app.repositories.agent import AgentRepository
from app.repositories.execution import ExecutionRepository
from app.repositories.task import TaskRepository
from app.schemas.common import PaginationParams
from app.schemas.task import TaskCreate, TaskUpdate

logger = logging.getLogger(__name__)

# A task's status follows its latest execution. TaskService is the only place that changes it.
TASK_STATUS_FOR: dict[ExecutionStatus, TaskStatus] = {
    ExecutionStatus.CREATED: TaskStatus.PENDING,
    ExecutionStatus.RUNNING: TaskStatus.IN_PROGRESS,
    ExecutionStatus.COMPLETED: TaskStatus.COMPLETED,
    ExecutionStatus.FAILED: TaskStatus.FAILED,
    ExecutionStatus.CANCELLED: TaskStatus.CANCELLED,
}

# Allowed task transitions. A finished task can be run again (back to pending); a queued one
# can fail without ever running (e.g. interrupted by shutdown).
_ALLOWED_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.PENDING: frozenset(
        {TaskStatus.PENDING, TaskStatus.IN_PROGRESS, TaskStatus.FAILED, TaskStatus.CANCELLED}
    ),
    TaskStatus.IN_PROGRESS: frozenset(
        {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}
    ),
    TaskStatus.COMPLETED: frozenset({TaskStatus.PENDING}),
    TaskStatus.FAILED: frozenset({TaskStatus.PENDING}),
    TaskStatus.CANCELLED: frozenset({TaskStatus.PENDING}),
}


class TaskService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.tasks = TaskRepository(session)
        self.agents = AgentRepository(session)
        self.executions = ExecutionRepository(session)

    async def _ensure_agent_owned(self, user: User, agent_id: int) -> None:
        agent = await self.agents.get(agent_id)
        if agent is None or agent.user_id != user.id:
            raise NotFoundError("Agent not found.")

    async def get_owned(self, user: User, task_id: int, *, for_delete: bool = False) -> Task:
        """Ownership check; ``for_delete`` also locks the task until the transaction ends."""
        if for_delete:
            task = await self.tasks.get_for_delete(task_id)
        else:
            task = await self.tasks.get(task_id)
        if task is None or task.user_id != user.id:
            raise NotFoundError("Task not found.")
        return task

    async def create(self, user: User, data: TaskCreate) -> Task:
        if data.agent_id is not None:
            await self._ensure_agent_owned(user, data.agent_id)
        # Status is not client-settable: every new task starts pending.
        values = {**data.model_dump(), "status": TaskStatus.PENDING.value}
        task = await self.tasks.create(user_id=user.id, values=values)
        await self.session.commit()
        return task

    async def list(
        self,
        user: User,
        params: PaginationParams,
        *,
        status: str | None = None,
        agent_id: int | None = None,
    ) -> tuple[Sequence[Task], int]:
        items = await self.tasks.list_for_user(
            user.id, limit=params.limit, offset=params.offset, status=status, agent_id=agent_id
        )
        return items, await self.tasks.count_for_user(user.id, status=status, agent_id=agent_id)

    async def update(self, user: User, task_id: int, data: TaskUpdate) -> Task:
        task = await self.get_owned(user, task_id)
        values = data.model_dump(exclude_unset=True)
        if values.get("agent_id") is not None:
            await self._ensure_agent_owned(user, values["agent_id"])
        if values:
            await self.tasks.update(task, values)
            await self.session.commit()
        return task

    async def delete(self, user: User, task_id: int) -> None:
        # Locked before the check, so no run can be created between the check and the delete
        # (the delete would cascade to it): one being created is waited for, then refuses it.
        task = await self.get_owned(user, task_id, for_delete=True)
        # Until executions can be cancelled, a queued or running one must finish first.
        if await self.executions.has_active_execution(task_id=task.id, user_id=user.id):
            raise ConflictError("This task has an execution queued or running.")
        await self.tasks.delete(task)
        await self.session.commit()

    async def record_execution_status(self, task_id: int, status: ExecutionStatus) -> None:
        """Move the task to the status matching its execution's new ``status``.

        Flushes only: the caller (ExecutionService) commits it together with the execution's
        own change. An unexpected transition is logged and skipped rather than raised, so it
        can never stop an execution's result from being saved.

        The task is re-read and locked rather than taken from this session: a request that
        created an execution may have waited for a previous run's result to commit, and the
        copy it loaded before waiting would show that run's old status.
        """
        task = await self.tasks.get_for_update(task_id)
        if task is None:
            return
        current, target = TaskStatus(task.status), TASK_STATUS_FOR[status]
        if target not in _ALLOWED_TRANSITIONS[current]:
            logger.error(
                "unexpected task status transition skipped",
                extra={"task_id": task_id, "from": current.value, "to": target.value},
            )
            return
        await self.tasks.update(task, {"status": target.value})
