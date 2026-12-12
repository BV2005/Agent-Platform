from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select, update

from app.db.base import utcnow
from app.models.agent import Agent
from app.models.enums import ExecutionStatus
from app.models.execution import Execution
from app.models.task import Task
from app.models.user import User
from app.repositories.base import BaseRepository
from app.repositories.exceptions import ExecutionAlreadyFinishedError
from app.schemas.execution import (
    INPUT_PREVIEW_CHARS,
    AgentSnapshot,
    ExecutionContext,
    ExecutionError,
)
from app.schemas.providers import ModelResponse

_TERMINAL_STATUSES = frozenset(
    {ExecutionStatus.COMPLETED, ExecutionStatus.FAILED, ExecutionStatus.CANCELLED}
)
_ACTIVE_STATUSES = (ExecutionStatus.CREATED, ExecutionStatus.RUNNING)


def _without_nul(value: Any) -> Any:
    """``value`` with NUL characters removed from every string, including nested JSON.

    PostgreSQL text and JSON columns reject NUL. Model output can contain it, and the save
    would then fail every retry, leaving the execution stuck as ``running``.
    """
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {_without_nul(key): _without_nul(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_without_nul(item) for item in value]
    return value


_INT32_MAX = 2_147_483_647  # the token columns are INTEGER


def _token_count(value: int | None) -> int | None:
    """A token count the INTEGER column can hold; ``None`` (unknown) if it cannot.

    A provider-reported count beyond the column's range would make the driver refuse the
    whole save, losing the run's result over a usage number.
    """
    return value if value is None or 0 <= value <= _INT32_MAX else None


def _response_metadata(response: ModelResponse) -> dict[str, Any]:
    """Token usage and provider metadata, stored for completed and failed runs alike."""
    return {
        "input_tokens": _token_count(response.input_tokens),
        "output_tokens": _token_count(response.output_tokens),
        "stop_reason": response.stop_reason,
        "response_model": response.model_name,
        "provider_request_id": response.provider_request_id,
    }


class ExecutionRepository(BaseRepository[Execution]):
    model = Execution

    async def create_execution(
        self,
        task_id: int,
        agent_id: int | None,
        agent_config: Agent | AgentSnapshot | dict[str, Any],
        *,
        input_prompt: str,
    ) -> Execution:
        if isinstance(agent_config, Agent):
            snapshot = AgentSnapshot.from_agent(agent_config).model_dump(mode="json")
        elif isinstance(agent_config, AgentSnapshot):
            snapshot = agent_config.model_dump(mode="json")
        else:
            snapshot = AgentSnapshot.model_validate(agent_config).model_dump(mode="json")
        return await self.add(
            Execution(
                task_id=task_id,
                agent_id=agent_id,
                agent_config=snapshot,
                input_prompt=input_prompt,
            )
        )

    async def create_for_agent(self, task_id: int, agent: Agent, *, input_prompt: str) -> Execution:
        return await self.create_execution(
            task_id=task_id,
            agent_id=agent.id,
            agent_config=agent,
            input_prompt=input_prompt,
        )

    async def get_execution(self, execution_id: int) -> Execution | None:
        return await self.get(entity_id=execution_id)

    async def get_executions(self, task_id: int) -> list[Execution]:
        result = await self.session.execute(
            select(Execution).where(Execution.task_id == task_id).order_by(Execution.execution_id)
        )
        return list(result.scalars().all())

    async def list_summaries(
        self,
        user_id: int,
        *,
        limit: int,
        offset: int,
        task_id: int | None = None,
        statuses: Sequence[ExecutionStatus] | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """One page of a user's executions as summary dicts, newest first, and the total.

        Only small columns are read: the prompt is cut to a preview in SQL, and the agent's
        name and model are read out of the snapshot, so large text never leaves the database.
        """
        conditions = [Task.user_id == user_id]
        if task_id is not None:
            conditions.append(Execution.task_id == task_id)
        if statuses:
            conditions.append(Execution.status.in_(statuses))
        rows = await self.session.execute(
            select(
                Execution.execution_id,
                Execution.task_id,
                Task.name.label("task_name"),
                Execution.agent_id,
                Execution.agent_config["name"].astext.label("agent_name"),
                Execution.agent_config["model"].astext.label("model"),
                Execution.status,
                func.left(Execution.input_prompt, INPUT_PREVIEW_CHARS).label("input_preview"),
                Execution.error,
                Execution.input_tokens,
                Execution.output_tokens,
                Execution.stop_reason,
                Execution.response_model,
                Execution.started_at,
                Execution.completed_at,
                Execution.created_at,
                Execution.updated_at,
            )
            .join(Task, Task.id == Execution.task_id)
            .where(*conditions)
            .order_by(Execution.execution_id.desc())
            .limit(limit)
            .offset(offset)
        )
        total = await self.session.scalar(
            select(func.count())
            .select_from(Execution)
            .join(Task, Task.id == Execution.task_id)
            .where(*conditions)
        )
        return [dict(row._mapping) for row in rows], total or 0

    async def status_counts(
        self, user_id: int, *, task_id: int | None = None
    ) -> dict[ExecutionStatus, int]:
        """How many of a user's executions (or one task's) are in each status."""
        stmt = (
            select(Execution.status, func.count())
            .join(Task, Task.id == Execution.task_id)
            .where(Task.user_id == user_id)
            .group_by(Execution.status)
        )
        if task_id is not None:
            stmt = stmt.where(Execution.task_id == task_id)
        counts = {status: 0 for status in ExecutionStatus}
        for status, count in (await self.session.execute(stmt)).all():
            counts[ExecutionStatus(status)] = count
        return counts

    async def has_active_execution(self, task_id: int, user_id: int) -> bool:
        """Whether this user's task has an execution that is queued (created) or running."""
        stmt = (
            select(Execution.execution_id)
            .join(Task, Task.id == Execution.task_id)
            .where(
                Execution.task_id == task_id,
                Task.user_id == user_id,
                Execution.status.in_(_ACTIVE_STATUSES),
            )
            .limit(1)
        )
        return (await self.session.execute(stmt)).first() is not None

    async def count_active_for_user(self, user_id: int) -> int:
        """How many executions of this user's tasks are queued (created) or running."""
        stmt = (
            select(func.count())
            .select_from(Execution)
            .join(Task, Task.id == Execution.task_id)
            .where(Task.user_id == user_id, Execution.status.in_(_ACTIVE_STATUSES))
        )
        return (await self.session.execute(stmt)).scalar_one()

    async def agent_has_active_execution(self, agent_id: int) -> bool:
        """Whether any execution of this agent is queued (created) or running."""
        stmt = (
            select(Execution.execution_id)
            .where(Execution.agent_id == agent_id, Execution.status.in_(_ACTIVE_STATUSES))
            .limit(1)
        )
        return (await self.session.execute(stmt)).first() is not None

    async def list_active_ids(self) -> list[int]:
        """Ids of every execution still queued (created) or running, oldest first."""
        stmt = (
            select(Execution.execution_id)
            .where(Execution.status.in_(_ACTIVE_STATUSES))
            .order_by(Execution.execution_id)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def claim(self, execution_id: int) -> Execution | None:
        """Atomically move a ``created`` execution to ``running``; ``None`` if not claimable.

        One UPDATE ... WHERE status = 'created' ... RETURNING statement: when several workers
        race for the same execution, exactly one gets the row back.
        """
        now = utcnow()
        stmt = (
            update(Execution)
            .where(
                Execution.execution_id == execution_id,
                Execution.status == ExecutionStatus.CREATED,
            )
            .values(status=ExecutionStatus.RUNNING, started_at=now, updated_at=now)
            .returning(Execution)
            .execution_options(synchronize_session=False)
        )
        execution = (await self.session.execute(stmt)).scalar_one_or_none()
        if execution is not None:
            # The session may hold this row from an earlier read; make it show the new values.
            await self.session.refresh(execution)
        return execution

    async def get_run_owner(self, task_id: int) -> tuple[int, str, str] | None:
        """The owner of a task's runs: ``(user_id, anthropic_auth, openai_auth)``, or None if
        the task is gone."""
        stmt = (
            select(User.id, User.anthropic_auth, User.openai_auth)
            .join(Task, Task.user_id == User.id)
            .where(Task.id == task_id)
        )
        row = (await self.session.execute(stmt)).one_or_none()
        return (row[0], row[1], row[2]) if row is not None else None

    async def update_status(self, execution: Execution, status: ExecutionStatus) -> Execution:
        """Set the status and stamp the lifecycle timestamps that go with it.

        A finished execution (completed, failed or cancelled) cannot be moved again:
        ``ExecutionAlreadyFinishedError``.
        """
        if execution.status in _TERMINAL_STATUSES:
            raise ExecutionAlreadyFinishedError(execution.execution_id, execution.status)
        now = utcnow()
        changes: dict[str, Any] = {"status": status}
        if status is ExecutionStatus.RUNNING and execution.started_at is None:
            changes["started_at"] = now
        changes["completed_at"] = now if status in _TERMINAL_STATUSES else None
        return await self.update(execution, changes)

    # Finishing an execution. Each method below returns the finished row, or ``None`` when
    # nothing was written because the execution is missing or has already finished: an
    # execution is finished exactly once, by whichever outcome gets there first.

    async def save_result(
        self,
        execution_id: int,
        final_output: str,
        context: ExecutionContext | None = None,
        *,
        response: ModelResponse | None = None,
    ) -> Execution | None:
        """Mark the execution completed with its final output (clears any earlier error).

        ``response`` adds the provider metadata: token usage, stop reason, model, request id.
        """
        values: dict[str, Any] = {"final_output": final_output, "error": None}
        if response is not None:
            values.update(_response_metadata(response))
        if context is not None:
            values["execution_context"] = context.model_dump(mode="json")
        return await self._finish(execution_id, ExecutionStatus.COMPLETED, values)

    async def save_failure(
        self,
        execution_id: int,
        error: ExecutionError,
        context: ExecutionContext | None = None,
        *,
        response: ModelResponse | None = None,
    ) -> Execution | None:
        """Mark the execution failed with a structured error.

        ``response`` is the provider's answer when the model did respond but the result was
        unusable (truncated, refused, ...): its text is kept as the partial ``final_output``
        and its token usage and metadata are recorded. Without it, any earlier output is
        cleared.
        """
        values: dict[str, Any] = {"error": error.model_dump(mode="json"), "final_output": None}
        if response is not None:
            values["final_output"] = response.task_output or None
            values.update(_response_metadata(response))
        if context is not None:
            values["execution_context"] = context.model_dump(mode="json")
        return await self._finish(execution_id, ExecutionStatus.FAILED, values)

    async def save_cancellation(
        self,
        execution_id: int,
        reason: ExecutionError,
        context: ExecutionContext | None = None,
    ) -> Execution | None:
        """Mark the execution cancelled (e.g. stopped by shutdown); ``reason`` says why."""
        values: dict[str, Any] = {"error": reason.model_dump(mode="json"), "final_output": None}
        if context is not None:
            values["execution_context"] = context.model_dump(mode="json")
        return await self._finish(execution_id, ExecutionStatus.CANCELLED, values)

    async def _finish(
        self, execution_id: int, status: ExecutionStatus, values: dict[str, Any]
    ) -> Execution | None:
        now = utcnow()
        changes = {**_without_nul(values), "status": status, "completed_at": now, "updated_at": now}
        return await self._update_if_active(execution_id, changes)

    async def _update_if_active(
        self, execution_id: int, changes: dict[str, Any]
    ) -> Execution | None:
        """Apply ``changes`` only while the execution is created or running, atomically.

        One UPDATE ... WHERE status IN ('created', 'running') ... RETURNING statement, like
        ``claim``: if two outcomes race to finish the same execution, exactly one is applied.
        """
        stmt = (
            update(Execution)
            .where(
                Execution.execution_id == execution_id,
                Execution.status.in_(_ACTIVE_STATUSES),
            )
            .values(**changes)
            .returning(Execution)
            .execution_options(synchronize_session=False)
        )
        execution = (await self.session.execute(stmt)).scalar_one_or_none()
        if execution is not None:
            # The session may hold this row from an earlier read; make it show the new values.
            await self.session.refresh(execution)
        return execution
