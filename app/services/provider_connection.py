"""How each user connects a provider: their own API key, or Sign in with ChatGPT.

There is no server-wide OpenAI key. A user's connection is either a saved API key
(``provider_credentials``, encrypted) or a ChatGPT sign-in (``chatgpt_connections``); the
``users.openai_auth`` column records which. Connecting one way replaces the other.
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import ServiceUnavailableError, UnprocessableError
from app.core.token_crypto import TokenCipher, TokenDecryptionError
from app.engine.exceptions import (
    EngineError,
    ProviderAuthenticationError,
    ProviderNotConnectedError,
    ProviderPermissionError,
)
from app.engine.providers.registry import ProviderRegistry
from app.integrations.chatgpt_oauth import ChatGPTOAuthClient
from app.models.agent import Agent
from app.models.provider_credential import ProviderCredential
from app.models.user import User
from app.repositories.chatgpt import ChatGPTConnectionRepository
from app.repositories.provider_credential import ProviderCredentialRepository
from app.schemas.connection import (
    CONNECTABLE_PROVIDERS,
    PROVIDER_LABELS,
    AgentRef,
    ConnectionMethod,
    ConnectionState,
    ProviderStatus,
    SignInAttempt,
)
from app.services.chatgpt import ChatGPTService

logger = logging.getLogger(__name__)

OPENAI = "openai"


class ProviderConnectionService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        registry: ProviderRegistry | None,
        cipher: TokenCipher | None,
    ) -> None:
        self.session = session
        self.registry = registry
        self.cipher = cipher
        self.credentials = ProviderCredentialRepository(session)
        self.chatgpt_connections = ChatGPTConnectionRepository(session)

    # --- state ----------------------------------------------------------------------------

    @property
    def available(self) -> bool:
        return (
            self.cipher is not None
            and self.registry is not None
            and OPENAI in self.registry.providers
        )

    def _cipher(self) -> TokenCipher:
        if self.cipher is None:
            raise ServiceUnavailableError(
                "Connecting OpenAI is turned off on this server: TOKEN_ENCRYPTION_KEY is not set."
            )
        return self.cipher

    async def state(self, user: User) -> tuple[ConnectionState, ConnectionMethod | None]:
        """How the user's OpenAI connection stands, and which method it uses."""
        if user.openai_auth == "chatgpt":
            connection = await self.chatgpt_connections.get_for_user(user.id)
            if connection is None:
                return "not_connected", None
            if connection.access_token is None:
                return "expired", "chatgpt"
            return "connected", "chatgpt"
        credential = await self.credentials.get_for_user(user.id, OPENAI)
        return ("connected", "api_key") if credential is not None else ("not_connected", None)

    async def agents_on(self, user: User, provider: str) -> list[AgentRef]:
        statement = (
            select(Agent.id, Agent.name, Agent.model)
            .where(Agent.user_id == user.id, Agent.provider == provider)
            .order_by(Agent.name)
        )
        rows = (await self.session.execute(statement)).all()
        return [AgentRef(id=id_, name=name, model=model) for id_, name, model in rows]

    async def status(self, user: User, sign_in: SignInAttempt) -> list[ProviderStatus]:
        statuses: list[ProviderStatus] = []
        for name in CONNECTABLE_PROVIDERS:
            state, method = await self.state(user)
            key_hint = account_email = None
            if method == "api_key":
                credential = await self.credentials.get_for_user(user.id, name)
                key_hint = credential.key_hint if credential is not None else None
            elif method == "chatgpt":
                connection = await self.chatgpt_connections.get_for_user(user.id)
                account_email = connection.account_email if connection is not None else None
            statuses.append(
                ProviderStatus(
                    name=name,
                    label=PROVIDER_LABELS[name],
                    available=self.available,
                    state=state,
                    method=method,
                    key_hint=key_hint,
                    account_email=account_email,
                    sign_in=sign_in,
                    agents=await self.agents_on(user, name) if state != "not_connected" else [],
                )
            )
        return statuses

    # --- API key ----------------------------------------------------------------------------

    async def save_api_key(self, user: User, api_key: str) -> None:
        """Check the key with OpenAI (by listing its models), then save it encrypted. This
        replaces a ChatGPT sign-in, if the user had one. Commits."""
        cipher = self._cipher()
        if len(api_key) < 8 or any(ch.isspace() for ch in api_key):
            raise UnprocessableError("That doesn't look like an OpenAI API key.")
        adapter = self.registry.providers.get(OPENAI) if self.registry is not None else None
        if adapter is None:
            raise ServiceUnavailableError("OpenAI is not available on this server.")
        try:
            await adapter.list_models(api_key)  # type: ignore[call-arg]
        except (ProviderAuthenticationError, ProviderPermissionError) as exc:
            raise UnprocessableError(
                "OpenAI rejected this API key. Check it and try again."
            ) from exc
        except EngineError as exc:
            raise ServiceUnavailableError(
                "Could not reach OpenAI to check the key. Try again."
            ) from exc
        credential = await self.credentials.get_for_user(user.id, OPENAI, for_update=True)
        if credential is None:
            credential = ProviderCredential(
                user_id=user.id, provider_name=OPENAI, api_key="", key_hint=""
            )
            self.session.add(credential)
        credential.api_key = cipher.encrypt(api_key)
        credential.key_hint = api_key[-4:]
        connection = await self.chatgpt_connections.get_for_user(user.id, for_update=True)
        if connection is not None:
            await self.chatgpt_connections.delete(connection)
        user.openai_auth = "api_key"
        await self.session.commit()

    async def api_key(self, user_id: int) -> str:
        """The user's own OpenAI API key, decrypted."""
        credential = await self.credentials.get_for_user(user_id, OPENAI)
        if credential is None:
            raise ProviderNotConnectedError(OPENAI)
        try:
            return self._cipher().decrypt(credential.api_key)
        except TokenDecryptionError:
            logger.warning("saved api key unreadable", extra={"user_id": user_id})
            raise ProviderNotConnectedError(OPENAI) from None

    # --- ChatGPT and disconnecting ------------------------------------------------------------

    async def use_chatgpt(self, user_id: int) -> None:
        """After a completed ChatGPT sign-in: make it the user's connection, replacing a saved
        API key. Commits."""
        user = await self.session.get(User, user_id, with_for_update=True)
        if user is None:
            return
        credential = await self.credentials.get_for_user(user_id, OPENAI, for_update=True)
        if credential is not None:
            await self.credentials.delete(credential)
        user.openai_auth = "chatgpt"
        await self.session.commit()

    async def disconnect(self, user: User) -> None:
        """Delete the user's saved API key and ChatGPT sign-in. Their OpenAI models are hidden
        and their OpenAI agents stop working until they connect again. Commits.

        OpenAI has no revoke endpoint for ChatGPT tokens; the user can also remove the app in
        their ChatGPT settings.
        """
        credential = await self.credentials.get_for_user(user.id, OPENAI, for_update=True)
        if credential is not None:
            await self.credentials.delete(credential)
        connection = await self.chatgpt_connections.get_for_user(user.id, for_update=True)
        if connection is not None:
            await self.chatgpt_connections.delete(connection)
        user.openai_auth = "api_key"
        await self.session.commit()


async def after_chatgpt_sign_in(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: int,
    *,
    registry: ProviderRegistry | None,
    oauth: ChatGPTOAuthClient,
    cipher: TokenCipher | None,
) -> None:
    """Make a just-completed ChatGPT sign-in the user's OpenAI connection (replacing a saved
    API key), then retrieve their plan's models. A failed retrieval leaves the connection in
    place; the user can retry with Refresh models."""
    from app.services.model_catalog import ModelCatalogService  # avoids an import cycle

    async with session_factory() as session:
        connections = ProviderConnectionService(session, registry=registry, cipher=cipher)
        await connections.use_chatgpt(user_id)
        user = await session.get(User, user_id)
        if user is None:
            return
        catalog = ModelCatalogService(
            session,
            registry,
            connections=connections,
            chatgpt=ChatGPTService(session, oauth=oauth, cipher=cipher),
        )
        await catalog.sync(user, OPENAI)
