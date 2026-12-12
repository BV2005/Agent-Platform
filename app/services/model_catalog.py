"""Each user's model catalog: list, add, edit, delete, and sync from a provider."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    UnprocessableError,
)
from app.db.base import utcnow
from app.engine.providers.adapters.openai import is_chat_model
from app.engine.providers.registry import ProviderRegistry
from app.integrations.chatgpt_oauth import ChatGPTOAuthError
from app.models.agent import Agent
from app.models.modelcatalog import ModelCatalog
from app.models.user import User
from app.repositories.modelcatalog import ModelCatalogRepository
from app.schemas.model import (
    SUPPORTED_PROVIDERS,
    ModelCreate,
    ModelRead,
    ModelUpdate,
    ProviderRead,
    SyncResult,
)
from app.schemas.providers import ModelInfo, ParameterRule, catalog_access
from app.services.chatgpt import ChatGPTService

# Bounds one account's catalog (a sync adds every model a provider lists).
MAX_MODELS_PER_USER = 500
SYNCABLE_PROVIDERS = SUPPORTED_PROVIDERS
_EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
# "enabled" thinking needs a token budget, which a single choice cannot carry.
_THINKING_TYPES_WITHOUT_EXTRA_FIELDS = ("adaptive", "disabled", "between_tools")


def _supported(node: Any) -> bool:
    return isinstance(node, dict) and node.get("supported") is True


def anthropic_model_info(raw: dict[str, Any]) -> ModelInfo:
    """Limits, capabilities and starting parameter rules from one GET /v1/models entry."""
    capabilities = raw.get("capabilities") or {}
    rules: dict[str, ParameterRule] = {
        "stop_sequences": ParameterRule(type="string_list", max_items=8),
    }
    effort = capabilities.get("effort") or {}
    levels = [level for level in _EFFORT_LEVELS if _supported(effort.get(level))]
    if levels:
        rules["effort"] = ParameterRule(
            type="choice", choices=levels, send_as="output_config.effort"
        )
    thinking = capabilities.get("thinking") or {}
    types = thinking.get("types") or {}
    thinking_types = [t for t in _THINKING_TYPES_WITHOUT_EXTRA_FIELDS if _supported(types.get(t))]
    if thinking_types:
        rules["thinking"] = ParameterRule(
            type="choice", choices=thinking_types, send_as="thinking.type"
        )
    vision = capabilities.get("image_input")
    return ModelInfo(
        provider_name="anthropic",
        model_name=raw["id"],
        display_name=raw.get("display_name") or None,
        context_window=raw.get("max_input_tokens"),
        max_output_tokens=raw.get("max_tokens"),
        supports_vision=_supported(vision) if isinstance(vision, dict) else None,
        capabilities=capabilities,
        parameters=rules,
    )


def openai_model_info(raw: dict[str, Any]) -> ModelInfo:
    """OpenAI's models API returns little beyond the id: the rest is filled in by hand."""
    return ModelInfo(provider_name="openai", model_name=raw["id"])


def chatgpt_model_info(slug: str, display_name: str | None) -> ModelInfo:
    """A model the user's ChatGPT plan offers. No parameter rules: plan usage rejects
    temperature, top_p and output limits, and documents no other parameters."""
    return ModelInfo(
        provider_name="openai", model_name=slug, display_name=display_name, access="chatgpt"
    )


def _as_dict(model: Any) -> dict[str, Any]:
    if hasattr(model, "model_dump"):
        return model.model_dump(mode="json")
    return dict(model)


class ModelCatalogService:
    def __init__(
        self,
        session: AsyncSession,
        registry: ProviderRegistry | None,
        *,
        chatgpt: ChatGPTService | None = None,
    ) -> None:
        self.session = session
        self.catalog = ModelCatalogRepository(session)
        self.registry = registry
        self.chatgpt = chatgpt

    # --- reads --------------------------------------------------------------

    def _configured(self) -> frozenset[str]:
        return frozenset(self.registry.providers) if self.registry is not None else frozenset()

    async def _agent_counts(self, owner_id: int) -> dict[tuple[str, str], int]:
        statement = (
            select(Agent.provider, Agent.model, func.count())
            .where(Agent.user_id == owner_id)
            .group_by(Agent.provider, Agent.model)
        )
        rows = (await self.session.execute(statement)).all()
        return {(provider, model): count for provider, model, count in rows}

    def _read(self, entry: ModelCatalog, counts: dict[tuple[str, str], int]) -> ModelRead:
        return ModelRead(
            id=entry.id,
            provider=entry.provider_name,
            model=entry.model_name,
            display_name=entry.display_name,
            context_window=entry.context_window,
            max_output_tokens=entry.max_output_tokens,
            supports_tools=entry.supports_tools,
            supports_vision=entry.supports_vision,
            capabilities=entry.capabilities or {},
            parameters=entry.parameters or {},
            source=entry.source,  # type: ignore[arg-type]  # manual | discovered (DB default)
            access=entry.access,  # type: ignore[arg-type]  # api | chatgpt
            synced_at=entry.synced_at,
            created_at=entry.created_at,
            updated_at=entry.updated_at,
            agents_using=counts.get((entry.provider_name, entry.model_name), 0),
            provider_configured=entry.provider_name in self._configured(),
        )

    async def _read_many(self, owner_id: int, entries: Sequence[ModelCatalog]) -> list[ModelRead]:
        counts = await self._agent_counts(owner_id)
        return [self._read(entry, counts) for entry in entries]

    async def list_models(self, user: User) -> list[ModelRead]:
        """The user's models for the credentials they use now, ordered by provider then model.

        With ChatGPT sign-in chosen for OpenAI, only the models synced through it are shown;
        with the API key, only the API ones.
        """
        entries = [
            entry
            for entry in await self.catalog.list_for_owner(user.id)
            if entry.access == catalog_access(entry.provider_name, user.openai_auth)
        ]
        return await self._read_many(user.id, entries)

    def list_providers(self) -> list[ProviderRead]:
        providers: list[ProviderRead] = []
        for name in SUPPORTED_PROVIDERS:
            adapter = self.registry.providers.get(name) if self.registry is not None else None
            credentials = sorted(getattr(adapter, "credentials", ()))
            providers.append(
                ProviderRead(name=name, configured=adapter is not None, credentials=credentials)
            )
        return providers

    # --- writes -------------------------------------------------------------

    async def _ensure_room(self, owner_id: int, adding: int = 1) -> None:
        count = len(await self.catalog.list_for_owner(owner_id))
        if count + adding > MAX_MODELS_PER_USER:
            raise UnprocessableError(
                f"A catalog can hold at most {MAX_MODELS_PER_USER} models; delete some first."
            )

    async def create(self, user: User, data: ModelCreate) -> ModelRead:
        if catalog_access(data.provider, user.openai_auth) == "chatgpt":
            raise UnprocessableError(
                "With ChatGPT sign-in, OpenAI models come from your plan: use Sync to add them."
            )
        await self._ensure_room(user.id)
        info = ModelInfo(
            provider_name=data.provider,
            model_name=data.model,
            display_name=data.display_name,
            context_window=data.context_window,
            max_output_tokens=data.max_output_tokens,
            supports_tools=data.supports_tools,
            supports_vision=data.supports_vision,
            parameters=data.parameters,
        )
        try:
            entry = await self.catalog.create(user.id, info, source="manual")
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError(
                f"'{data.model}' ({data.provider}) is already in your catalog."
            ) from exc
        await self.session.refresh(entry)
        return (await self._read_many(user.id, [entry]))[0]

    async def update(self, user: User, model_id: int, data: ModelUpdate) -> ModelRead:
        entry = await self.catalog.get_owned_for_update(user.id, model_id)
        if entry is None:
            raise NotFoundError("Model not found.")
        values = data.model_dump(exclude_unset=True)
        if "parameters" in values:
            if data.parameters is None:
                raise UnprocessableError("parameters cannot be null; send {} for none.")
            values["parameters"] = {
                name: rule.model_dump(mode="json", exclude_none=True)
                for name, rule in data.parameters.items()
            }
        await self.catalog.update(entry, values)
        await self.session.commit()
        await self.session.refresh(entry)
        return (await self._read_many(user.id, [entry]))[0]

    async def delete(self, user: User, model_id: int) -> None:
        """Delete a model unless one of the user's agents uses it (409).

        The row is locked first; agent saves share-lock it, so an agent being saved with this
        model is waited for and then counted, and none can be saved with it afterwards.
        """
        entry = await self.catalog.get_owned_for_update(user.id, model_id)
        if entry is None:
            raise NotFoundError("Model not found.")
        using = await self.catalog.count_agents_using(
            user.id, entry.provider_name, entry.model_name
        )
        if using:
            noun = "agent uses" if using == 1 else "agents use"
            raise ConflictError(
                f"{using} {noun} this model. Switch them to another model first."
            )
        await self.catalog.delete(entry)
        await self.session.commit()

    async def _chatgpt_models(self, user: User) -> list[ModelInfo]:
        """The models the user's ChatGPT plan offers, listed with their own token."""
        if self.chatgpt is None:
            raise ServiceUnavailableError("Sign in with ChatGPT is not available on this server.")
        token = await self.chatgpt.access_token(user.id)  # refreshed first if needed
        # Commit any refresh (and release the connection lock) before the listing request.
        await self.session.commit()
        try:
            listed = await self.chatgpt.oauth.list_models(token)
        except ChatGPTOAuthError as exc:
            raise ServiceUnavailableError(f"Could not list your ChatGPT models: {exc}") from exc
        return [chatgpt_model_info(model.slug, model.display_name) for model in listed]

    async def sync(self, user: User, provider: str) -> SyncResult:
        """Add the provider's models to the user's catalog, or refresh those already there.

        Limits and capabilities are refreshed; parameter rules the user set are kept. New
        Anthropic models get starting rules from their capabilities.
        """
        if provider not in SYNCABLE_PROVIDERS:
            raise UnprocessableError(
                f"Sync is available for {', '.join(SYNCABLE_PROVIDERS)}; add '{provider}' "
                "models by hand."
            )
        adapter = self.registry.providers.get(provider) if self.registry is not None else None
        if adapter is None:
            raise ServiceUnavailableError(f"'{provider}' is not configured on this server.")
        access = catalog_access(provider, user.openai_auth)
        if access == "chatgpt":
            infos = await self._chatgpt_models(user)
        else:
            credential = user.anthropic_auth if provider == "anthropic" else "api_key"
            listed = [_as_dict(model) for model in await adapter.list_models(credential)]
            to_info = anthropic_model_info if provider == "anthropic" else openai_model_info
            # The adapter filters too; this keeps the catalog to chat models whatever it returns.
            infos = [
                to_info(raw)
                for raw in listed
                if raw.get("id") and (provider != "openai" or is_chat_model(raw["id"]))
            ]

        existing = {
            entry.model_name for entry in await self.catalog.list_for_owner(user.id)
            if entry.provider_name == provider and entry.access == access
        }
        new = sum(1 for info in infos if info.model_name not in existing)
        await self._ensure_room(user.id, adding=new)

        synced_at = utcnow()
        entries: list[ModelCatalog] = []
        added = updated = 0
        for info in infos:
            entry, created = await self.catalog.apply_discovered(user.id, info, synced_at=synced_at)
            entries.append(entry)
            if created:
                added += 1
            else:
                updated += 1
        try:
            await self.session.commit()
        except IntegrityError as exc:  # a concurrent sync added the same model first
            await self.session.rollback()
            raise ConflictError(
                "Another sync changed your catalog at the same time; retry."
            ) from exc
        for entry in entries:
            await self.session.refresh(entry)
        return SyncResult(
            provider=provider,
            added=added,
            updated=updated,
            models=await self._read_many(user.id, entries),
        )

