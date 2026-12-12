from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select

from app.models.agent import Agent
from app.repositories.base import BaseRepository


class AgentRepository(BaseRepository[Agent]):
    model = Agent

    async def create(self, *, user_id: int, values: dict[str, Any]) -> Agent:
        return await self.add(Agent(user_id=user_id, **values))
    async def get_by_id(self, agent_id: int) -> Agent|None:
        agent = await self.session.execute(select(Agent).where(Agent.id == agent_id))
        return agent.scalar_one_or_none()
    async def get_for_update(self, agent_id: int) -> Agent | None:
        """The agent, row-locked until the transaction ends: other updates or a delete wait.

        ``FOR NO KEY UPDATE``, not ``FOR UPDATE``: creating an execution takes a key-share lock
        on its agent (the foreign key), and must not wait for an agent edit.
        """
        result = await self.session.execute(
            select(Agent)
            .where(Agent.id == agent_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def get_for_delete(self, agent_id: int) -> Agent | None:
        """The agent, locked with ``FOR UPDATE`` until the transaction ends.

        Unlike ``get_for_update``, this conflicts with the key-share lock that creating an
        execution takes on its agent: a run being created is waited for (and is then visible),
        and a run created after this lock waits for the delete and finds the agent gone.
        """
        result = await self.session.execute(
            select(Agent)
            .where(Agent.id == agent_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def list_for_user(self, user_id: int, *, limit: int, offset: int) -> Sequence[Agent]:
        result = await self.session.execute(
            select(Agent)
            .where(Agent.user_id == user_id)
            .order_by(Agent.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return result.scalars().all()

    async def count_for_user(self, user_id: int) -> int:
        result = await self.session.execute(
            select(func.count()).select_from(Agent).where(Agent.user_id == user_id)
        )
        return result.scalar_one()
