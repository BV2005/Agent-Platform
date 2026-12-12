from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import Select, func, select

from app.models.task import Task
from app.repositories.base import BaseRepository


class TaskRepository(BaseRepository[Task]):
    model = Task

    async def create(self, *, user_id: int, values: dict[str, Any]) -> Task:
        return await self.add(Task(user_id=user_id, **values))

    async def get_for_update(self, task_id: int) -> Task | None:
        """The task read fresh from the database, row-locked until the transaction ends.

        Fresh: a copy this session loaded earlier may be out of date, e.g. when the request
        waited for another transaction's commit in between. ``FOR NO KEY UPDATE``, not ``FOR
        UPDATE``: creating an execution takes a key-share lock on its task (the foreign key),
        and must not wait for a status change.
        """
        return await self.session.get(
            Task, task_id, populate_existing=True, with_for_update={"key_share": True}
        )

    async def get_for_delete(self, task_id: int) -> Task | None:
        """The task, locked with ``FOR UPDATE`` until the transaction ends.

        This conflicts with the key-share lock that creating an execution takes on its task:
        a run being created is waited for (and is then visible), and a run created after this
        lock waits for the delete and finds the task gone.
        """
        return await self.session.get(Task, task_id, populate_existing=True, with_for_update=True)

    @staticmethod
    def _filtered(
        stmt: Select[Any], user_id: int, status: str | None, agent_id: int | None
    ) -> Select[Any]:
        stmt = stmt.where(Task.user_id == user_id)
        if status is not None:
            stmt = stmt.where(Task.status == status)
        if agent_id is not None:
            stmt = stmt.where(Task.agent_id == agent_id)
        return stmt

    async def list_for_user(
        self,
        user_id: int,
        *,
        limit: int,
        offset: int,
        status: str | None = None,
        agent_id: int | None = None,
    ) -> Sequence[Task]:
        stmt = self._filtered(select(Task), user_id, status, agent_id)
        result = await self.session.execute(
            stmt.order_by(Task.id.desc()).limit(limit).offset(offset)
        )
        return result.scalars().all()

    async def count_for_user(
        self, user_id: int, *, status: str | None = None, agent_id: int | None = None
    ) -> int:
        stmt = self._filtered(select(func.count()).select_from(Task), user_id, status, agent_id)
        return (await self.session.execute(stmt)).scalar_one()
