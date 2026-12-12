from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, select

from app.models.agent import Agent
from app.models.modelcatalog import ModelCatalog
from app.repositories.base import BaseRepository
from app.repositories.exceptions import ModelNotFoundError
from app.schemas.providers import ModelInfo

# Columns a discovery sync refreshes. Parameter rules are not among them: the user owns those.
SYNCED_FIELDS = (
    "display_name",
    "context_window",
    "max_output_tokens",
    "supports_tools",
    "supports_vision",
    "capabilities",
)

CatalogKey = tuple[int, str, str, str]  # (owner_id, provider, model, access)


def to_model_info(entry: ModelCatalog) -> ModelInfo:
    return ModelInfo(
        provider_name=entry.provider_name,
        model_name=entry.model_name,
        display_name=entry.display_name,
        context_window=entry.context_window,
        max_output_tokens=entry.max_output_tokens,
        supports_tools=entry.supports_tools,
        supports_vision=entry.supports_vision,
        capabilities=entry.capabilities or {},
        parameters=entry.parameters or {},
        access=entry.access,  # type: ignore[arg-type]  # api | chatgpt
    )


def to_columns(model: ModelInfo) -> dict[str, Any]:
    """ModelInfo as column values (parameter rules stored as plain JSON)."""
    data = model.model_dump(mode="json", exclude_none=False)
    data["parameters"] = {
        name: rule.model_dump(mode="json", exclude_none=True)
        for name, rule in model.parameters.items()
    }
    return data


class ModelCatalogRepository(BaseRepository[ModelCatalog]):
    model = ModelCatalog

    async def get_entry(
        self,
        owner_id: int,
        provider_name: str,
        model_name: str,
        access: str = "api",
        *,
        share_lock: bool = False,
    ) -> ModelCatalog | None:
        """One owner's catalog row for an access. ``share_lock`` holds it (FOR SHARE) until the
        commit, so a concurrent delete waits and then sees what this transaction wrote."""
        statement = select(ModelCatalog).where(
            ModelCatalog.owner_id == owner_id,
            ModelCatalog.provider_name == provider_name,
            ModelCatalog.model_name == model_name,
            ModelCatalog.access == access,
        )
        if share_lock:
            statement = statement.with_for_update(read=True)
        return (await self.session.execute(statement)).scalar_one_or_none()

    async def get_model(
        self,
        owner_id: int,
        provider_name: str,
        model_name: str,
        access: str = "api",
        *,
        share_lock: bool = False,
    ) -> ModelInfo:
        entry = await self.get_entry(
            owner_id, provider_name, model_name, access, share_lock=share_lock
        )
        if entry is None:
            raise ModelNotFoundError(provider_name, model_name)
        return to_model_info(entry)

    async def get_owned_for_update(self, owner_id: int, entry_id: int) -> ModelCatalog | None:
        """One owner's row by id, locked (FOR UPDATE) until the commit."""
        statement = (
            select(ModelCatalog)
            .where(ModelCatalog.id == entry_id, ModelCatalog.owner_id == owner_id)
            .with_for_update()
        )
        return (await self.session.execute(statement)).scalar_one_or_none()

    async def list_for_owner(self, owner_id: int) -> Sequence[ModelCatalog]:
        statement = (
            select(ModelCatalog)
            .where(ModelCatalog.owner_id == owner_id)
            .order_by(ModelCatalog.provider_name, ModelCatalog.model_name)
        )
        return (await self.session.execute(statement)).scalars().all()

    async def get_all_models(self) -> dict[CatalogKey, ModelInfo]:
        """Every user's catalog, keyed by (owner_id, provider, model, access): the engine's
        startup copy."""
        statement = select(ModelCatalog).order_by(
            ModelCatalog.owner_id, ModelCatalog.provider_name, ModelCatalog.model_name
        )
        entries = (await self.session.execute(statement)).scalars().all()
        return {
            (entry.owner_id, entry.provider_name, entry.model_name, entry.access): to_model_info(
                entry
            )
            for entry in entries
        }

    async def create(self, owner_id: int, model: ModelInfo, *, source: str) -> ModelCatalog:
        entry = ModelCatalog(owner_id=owner_id, source=source, **to_columns(model))
        return await self.add(entry)

    async def apply_discovered(
        self, owner_id: int, model: ModelInfo, *, synced_at: datetime
    ) -> tuple[ModelCatalog, bool]:
        """Add a discovered model, or refresh the synced fields of the existing row.

        Returns ``(row, created)``. An existing row keeps its parameter rules (the user owns
        them) and its ``source``; only limits and capabilities are refreshed.
        """
        columns = to_columns(model)
        existing = await self.get_entry(
            owner_id, model.provider_name, model.model_name, model.access
        )
        if existing is None:
            entry = ModelCatalog(
                owner_id=owner_id, source="discovered", synced_at=synced_at, **columns
            )
            return await self.add(entry), True
        for field in SYNCED_FIELDS:
            value = columns[field]
            if field == "display_name" and value is None:
                continue  # never blank a name the user set
            setattr(existing, field, value)
        existing.synced_at = synced_at
        await self.session.flush()
        return existing, False

    async def count_agents_using(self, owner_id: int, provider_name: str, model_name: str) -> int:
        statement = (
            select(func.count())
            .select_from(Agent)
            .where(
                Agent.user_id == owner_id,
                Agent.provider == provider_name,
                Agent.model == model_name,
            )
        )
        return int((await self.session.execute(statement)).scalar_one())
