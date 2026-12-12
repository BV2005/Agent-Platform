from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.engine.model_config import ModelConfigValidationError, ModelConfigValidator
from app.models.agent import Agent
from app.models.task import Task
from app.models.user import User
from app.repositories.agent import AgentRepository
from app.repositories.exceptions import ModelNotFoundError
from app.repositories.execution import ExecutionRepository
from app.repositories.modelcatalog import ModelCatalogRepository
from app.repositories.task import TaskRepository
from app.schemas.agent import (
    AgentConfig,
    AgentCreate,
    AgentOutputRead,
    AgentRuntimeStatus,
    AgentStatusRead,
    AgentUpdate,
)
from app.schemas.common import PaginationParams
from app.schemas.providers import catalog_access


def _same_instant(client_value: datetime, stored: datetime) -> bool:
    """Whether two timestamps are the same moment; one without a timezone is taken as UTC."""
    if client_value.tzinfo is None:
        client_value = client_value.replace(tzinfo=UTC)
    if stored.tzinfo is None:
        stored = stored.replace(tzinfo=UTC)
    return client_value == stored


class AgentService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.agents = AgentRepository(session)
        self.tasks = TaskRepository(session)
        self.executions = ExecutionRepository(session)
        self.model_catalog = ModelCatalogRepository(session)
        self.config_validator = ModelConfigValidator()

    async def get_owned(
        self, user: User, agent_id: int, *, for_update: bool = False, for_delete: bool = False
    ) -> Agent:
        """Ownership check. Someone else's agent is indistinguishable from a missing one.

        ``for_update`` / ``for_delete`` also row-lock the agent until the transaction ends
        (see ``AgentRepository.get_for_update`` and ``get_for_delete``).
        """
        if for_delete:
            agent = await self.agents.get_for_delete(agent_id)
        elif for_update:
            agent = await self.agents.get_for_update(agent_id)
        else:
            agent = await self.agents.get(agent_id)
        if agent is None or agent.user_id != user.id:
            raise NotFoundError("Agent not found.")
        return agent

    async def create(self, user: User, data: AgentCreate) -> Agent:
        try:
            # Share-locked until the commit: deleting this model waits, then counts this agent.
            model = await self.model_catalog.get_model(
                user.id,
                data.provider,
                data.model,
                catalog_access(data.provider, user.openai_auth),
                share_lock=True,
            )
        except ModelNotFoundError as exc:
            raise UnprocessableError(str(exc)) from exc
        try:
            validated_config = self.config_validator.validate(data.config, model)
        except ModelConfigValidationError as exc:
            raise UnprocessableError(str(exc)) from exc
        values = data.model_dump(exclude={"config"})
        values["config"] = validated_config.to_storage()
        agent = await self.agents.create(user_id=user.id, values=values)
        await self.session.commit()
        return agent

    async def list(self, user: User, params: PaginationParams) -> tuple[Sequence[Agent], int]:
        items = await self.agents.list_for_user(user.id, limit=params.limit, offset=params.offset)
        return items, await self.agents.count_for_user(user.id)

    async def update(
            self,
            user: User,
            agent_id: int,
            data: AgentUpdate
    ) -> Agent:

        # 1. Verify ownership and retrieve existing agent, row-locked until the commit: a
        #    concurrent update waits and then works on this one's result, instead of merging
        #    and validating against the same old copy.
        agent = await self.get_owned(user, agent_id, for_update=True)
        if data.expected_updated_at is not None and not _same_instant(
            data.expected_updated_at, agent.updated_at
        ):
            raise ConflictError(
                "This agent was changed after you loaded it. Reload it and try again."
            )

        # 2. Extract only fields explicitly supplied by client
        values = data.model_dump(
            exclude_unset=True,
            exclude={"config", "expected_updated_at"}
        )

        # 3. Determine effective provider and model
        provider_name = values.get("provider", agent.provider)
        model_name = values.get("model", agent.model)

        if provider_name is None or model_name is None:
            raise UnprocessableError("Agent provider and model must be configured.")

        # 4. Build effective configuration
        existing_config = AgentConfig.model_validate(agent.config)

        if "config" in data.model_fields_set:
            if data.config is None:
                raise UnprocessableError("Configuration cannot be null.")

            updates = data.config.model_dump(exclude_unset=True)

            merged_config = existing_config.model_dump()
            merged_config.update(updates)
            new_config = AgentConfig.model_validate(merged_config)
        else:
            new_config = existing_config
        try:
            model_info = await self.model_catalog.get_model(
                user.id,
                provider_name,
                model_name,
                catalog_access(provider_name, user.openai_auth),
                share_lock=True,
            )
            validated_config = self.config_validator.validate(
                new_config,
                model_info
            )

        except (ModelNotFoundError, ModelConfigValidationError) as exc:
            raise UnprocessableError(str(exc)) from exc

        # 6. Add validated configuration to update values
        if "config" in data.model_fields_set:
            values["config"] = validated_config.to_storage()

        # 7. Persist changes
        if values:
            await self.agents.update(agent, values)
            await self.session.commit()

        return agent

    async def delete(self, user: User, agent_id: int) -> None:
        """Delete the agent and, through the database, all its executions.

        Its tasks are kept (the database sets ``tasks.agent_id`` to NULL). Refused with 409
        while one of its executions is queued or running: deleting it would remove the
        execution under the worker, losing its result and leaving its task ``in_progress``.

        The agent is locked before the check, so no run can be created between the check and
        the delete: one being created is waited for and then refuses the delete.
        """
        agent = await self.get_owned(user, agent_id, for_delete=True)
        if await self.executions.agent_has_active_execution(agent.id):
            raise ConflictError("This agent has an execution queued or running.")
        await self.agents.delete(agent)
        await self.session.commit()

    async def list_tasks(
        self, user: User, agent_id: int, params: PaginationParams, status: str | None = None
    ) -> tuple[Sequence[Task], int]:
        await self.get_owned(user, agent_id)
        items = await self.tasks.list_for_user(
            user.id, limit=params.limit, offset=params.offset, status=status, agent_id=agent_id
        )
        total = await self.tasks.count_for_user(user.id, status=status, agent_id=agent_id)
        return items, total

    async def get_status(self, user: User, agent_id: int) -> AgentStatusRead:
        agent = await self.get_owned(user, agent_id)
        return AgentStatusRead(
            agent_id=agent.id,
            status=AgentRuntimeStatus.UNAVAILABLE,
            execution_enabled=False,
            message=(
                "Agents have no status of their own. Run a task with POST "
                "/api/v1/tasks/{task_id}/executions and read each run's status at "
                "GET /api/v1/executions/{execution_id}."
            ),
        )

    async def get_output(self, user: User, agent_id: int) -> AgentOutputRead:
        agent = await self.get_owned(user, agent_id)
        return AgentOutputRead(
            agent_id=agent.id,
            available=False,
            output=None,
            message=(
                "Agents have no output of their own. Each run's output is stored on its "
                "execution: GET /api/v1/executions/{execution_id}."
            ),
        )
