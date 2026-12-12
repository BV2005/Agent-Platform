"""Each user's Sign in with ChatGPT connection: storing, refreshing and using its tokens."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.token_crypto import TokenCipher, TokenDecryptionError
from app.db.base import utcnow
from app.engine.exceptions import (
    ChatGPTSignInRequiredError,
    ProviderConnectionError,
    ProviderCredentialUnavailableError,
)
from app.integrations.chatgpt_oauth import ChatGPTOAuthClient, ChatGPTOAuthError, TokenSet
from app.models.chatgpt import ChatGPTConnection
from app.models.user import User
from app.repositories.chatgpt import ChatGPTConnectionRepository

logger = logging.getLogger(__name__)

# Refresh this long before the access token (valid for an hour) expires, so a run that starts
# just before expiry does not have its token run out mid-request.
REFRESH_MARGIN = timedelta(minutes=5)
_EXPIRED = (
    "Your ChatGPT sign-in has expired or was revoked. Sign in with ChatGPT again in Settings."
)


class ChatGPTService:
    def __init__(
        self, session: AsyncSession, *, oauth: ChatGPTOAuthClient, cipher: TokenCipher | None
    ) -> None:
        self.session = session
        self.oauth = oauth
        self.cipher = cipher
        self.connections = ChatGPTConnectionRepository(session)

    @property
    def available(self) -> bool:
        return self.cipher is not None

    def _cipher(self) -> TokenCipher:
        if self.cipher is None:
            raise ProviderCredentialUnavailableError("openai", "chatgpt")
        return self.cipher

    async def connection(self, user_id: int) -> ChatGPTConnection | None:
        return await self.connections.get_for_user(user_id)

    async def save_sign_in(
        self, user_id: int, *, client_id: str, tokens: TokenSet, claims: dict[str, Any]
    ) -> None:
        """Store a verified sign-in (replacing any earlier one) and commit."""
        cipher = self._cipher()
        connection = await self.connections.get_for_user(user_id, for_update=True)
        if connection is None:
            connection = ChatGPTConnection(user_id=user_id, client_id=client_id, account_subject="")
            self.session.add(connection)
        connection.client_id = client_id
        connection.account_subject = str(claims["sub"])
        email = claims.get("email")
        connection.account_email = email if isinstance(email, str) else None
        self._store_tokens(connection, tokens, cipher)
        await self.session.commit()

    def _store_tokens(
        self, connection: ChatGPTConnection, tokens: TokenSet, cipher: TokenCipher
    ) -> None:
        # Replaced together, as OpenAI asks: a rotated refresh token must never be paired with
        # an older access token, or the old refresh token reused.
        connection.access_token = cipher.encrypt(tokens.access_token)
        if tokens.refresh_token:
            connection.refresh_token = cipher.encrypt(tokens.refresh_token)
        if tokens.id_token:
            connection.id_token = cipher.encrypt(tokens.id_token)
        connection.scope = tokens.scope
        connection.expires_at = utcnow() + timedelta(seconds=tokens.expires_in)

    async def _clear(self, connection: ChatGPTConnection) -> None:
        """Forget unusable tokens (keeping the registration) and commit at once, so this sticks
        even if the caller's transaction is rolled back afterwards."""
        connection.access_token = connection.refresh_token = connection.id_token = None
        connection.expires_at = None
        await self.session.commit()

    async def disconnect(self, user: User) -> None:
        """Delete the user's ChatGPT tokens and registration from this server.

        OpenAI has no revoke endpoint for these tokens; the user can also remove the app in
        their ChatGPT settings.
        """
        connection = await self.connections.get_for_user(user.id, for_update=True)
        if connection is not None:
            await self.connections.delete(connection)
        await self.session.commit()

    async def access_token(self, user_id: int) -> str:
        """A usable access token for the user, refreshed first if it is about to expire.

        The connection row stays locked until the caller commits, so concurrent runs never
        refresh with the same single-use refresh token. Raises ChatGPTSignInRequiredError
        when the user has to sign in (again).
        """
        cipher = self._cipher()
        connection = await self.connections.get_for_user(user_id, for_update=True)
        if connection is None or connection.access_token is None:
            raise ChatGPTSignInRequiredError()
        try:
            expires_at = connection.expires_at
            if expires_at is not None and expires_at - utcnow() > REFRESH_MARGIN:
                return cipher.decrypt(connection.access_token)
            if connection.refresh_token is None:
                await self._clear(connection)
                raise ChatGPTSignInRequiredError(_EXPIRED)
            refresh_token = cipher.decrypt(connection.refresh_token)
        except TokenDecryptionError:
            logger.warning(
                "chatgpt tokens unreadable; sign-in required", extra={"user_id": user_id}
            )
            await self._clear(connection)
            raise ChatGPTSignInRequiredError(
                "Your ChatGPT sign-in can't be read (the server's encryption key changed). "
                "Sign in with ChatGPT again in Settings."
            ) from None
        try:
            tokens = await self.oauth.refresh(
                client_id=connection.client_id, refresh_token=refresh_token
            )
        except ChatGPTOAuthError as exc:
            logger.warning(
                "chatgpt token refresh failed",
                extra={"user_id": user_id, "error_code": exc.code, "status": exc.status},
            )
            if exc.terminal or exc.code == "invalid_client":
                await self._clear(connection)
                raise ChatGPTSignInRequiredError(_EXPIRED) from exc
            raise ProviderConnectionError(
                "openai", "Could not refresh your ChatGPT sign-in. Try again shortly."
            ) from exc
        self._store_tokens(connection, tokens, cipher)
        await self.session.flush()
        return tokens.access_token
