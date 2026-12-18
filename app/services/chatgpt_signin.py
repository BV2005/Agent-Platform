"""Browser sign-in with ChatGPT: attempts in progress and the temporary loopback listener.

OpenAI returns the browser to ``http://127.0.0.1:<port>/auth/callback`` (only the port may
vary), so the sign-in only works with the browser on the same machine as this server. The
listener is a minimal HTTP server that exists only while at least one attempt is pending,
and closes once none is (or when the last one expires). One process runs it; attempts live
in memory, like the execution queues.
"""

from __future__ import annotations

import asyncio
import html
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import ServiceUnavailableError
from app.core.token_crypto import TokenCipher
from app.integrations import chatgpt_oauth as oauth
from app.integrations.chatgpt_oauth import ChatGPTOAuthClient, ChatGPTOAuthError
from app.repositories.chatgpt import ChatGPTConnectionRepository
from app.services.chatgpt import ChatGPTService

logger = logging.getLogger(__name__)

ATTEMPT_TTL_SECONDS = 600.0
_READ_TIMEOUT_SECONDS = 10.0
_MAX_REQUEST_LINE = 8192
_REASONS = {200: "OK", 400: "Bad Request", 404: "Not Found", 500: "Internal Server Error"}


@dataclass
class _Attempt:
    user_id: int
    verifier: str
    nonce: str
    # The client ID sent on the authorize request; None for a first registration.
    client_id: str | None
    started: float


class ChatGPTSignInManager:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        oauth_client: ChatGPTOAuthClient,
        cipher: TokenCipher | None,
        port: int,
        on_signed_in: Callable[[int], Awaitable[None]] | None = None,
    ) -> None:
        self.session_factory = session_factory
        # Called with the user's id once their sign-in is saved: makes it their connection
        # and retrieves their plan's models. Its failure does not undo the sign-in.
        self.on_signed_in = on_signed_in
        self.oauth = oauth_client
        self.cipher = cipher
        self.port = port
        self._attempts: dict[str, _Attempt] = {}  # by state
        self._failures: dict[int, str] = {}  # user id -> why their last attempt failed
        self._server: asyncio.Server | None = None
        self._lock = asyncio.Lock()
        self._expiry: asyncio.TimerHandle | None = None

    @property
    def listening(self) -> bool:
        return self._server is not None

    # --- attempts -----------------------------------------------------------------------

    def _purge_expired(self) -> None:
        cutoff = time.monotonic() - ATTEMPT_TTL_SECONDS
        for state, attempt in list(self._attempts.items()):
            if attempt.started < cutoff:
                del self._attempts[state]
                self._failures[attempt.user_id] = "The sign-in took too long. Try again."

    def attempt_state(self, user_id: int) -> tuple[str, str | None]:
        """("pending" | "failed" | "idle", message) for the user's latest attempt."""
        self._purge_expired()
        if any(a.user_id == user_id for a in self._attempts.values()):
            return "pending", None
        failure = self._failures.get(user_id)
        return ("failed", failure) if failure else ("idle", None)

    async def start(self, user_id: int) -> str:
        """Begin a sign-in for the user and return the URL to open in the browser."""
        if self.cipher is None:
            raise ServiceUnavailableError(
                "Sign in with ChatGPT is turned off on this server: TOKEN_ENCRYPTION_KEY is "
                "not set."
            )
        async with self.session_factory() as session:
            repository = ChatGPTConnectionRepository(session)
            host_id = await repository.host_id()
            connection = await repository.get_for_user(user_id)
            client_id = connection.client_id if connection is not None else None
            await session.commit()
        async with self._lock:
            self._purge_expired()
            # A new attempt replaces the user's earlier ones: only the latest tab can finish.
            for state, attempt in list(self._attempts.items()):
                if attempt.user_id == user_id:
                    del self._attempts[state]
            self._failures.pop(user_id, None)
            await self._ensure_listening()
            state, nonce = oauth.random_token(), oauth.random_token()
            verifier, challenge = oauth.pkce_pair()
            self._attempts[state] = _Attempt(user_id, verifier, nonce, client_id, time.monotonic())
            self._schedule_expiry()
        return oauth.authorize_url(
            client_id=client_id,
            host_id=host_id,
            port=self.port,
            state=state,
            nonce=nonce,
            code_challenge=challenge,
        )

    async def complete(self, params: dict[str, str]) -> tuple[bool, str]:
        """Finish the attempt a callback belongs to: (succeeded, message for the browser)."""
        async with self._lock:
            self._purge_expired()
            attempt = self._attempts.pop(params.get("state", ""), None)
        try:
            if attempt is None:
                return False, (
                    "This sign-in link is no longer valid. Start again from the Models page."
                )
            ok, message = await self._finish(attempt, params)
            if ok:
                self._failures.pop(attempt.user_id, None)
            else:
                self._failures[attempt.user_id] = message
            return ok, message
        finally:
            await self._stop_if_idle()

    async def _finish(self, attempt: _Attempt, params: dict[str, str]) -> tuple[bool, str]:
        if "error" in params:
            if params["error"] == "access_denied":
                return False, "Sign-in was cancelled."
            logger.info("chatgpt sign-in refused", extra={"error": params["error"][:64]})
            return False, "OpenAI did not complete the sign-in. Try again."
        code = params.get("code")
        if not code:
            return False, "OpenAI's response had no authorization code. Try again."
        returned = params.get("client_id")
        if attempt.client_id is None:
            # A first registration must return the client ID OpenAI issued for this app.
            if not returned or returned == oauth.DYNAMIC_CLIENT_ID:
                return False, "OpenAI did not finish registering this app. Try again."
            client_id = returned
        else:
            if returned and returned != attempt.client_id:
                return False, "OpenAI returned a different app registration; sign-in rejected."
            client_id = attempt.client_id
        try:
            tokens = await self.oauth.exchange_code(
                client_id=client_id, code=code, code_verifier=attempt.verifier, port=self.port
            )
            if oauth.PLAN_USAGE_SCOPE not in tokens.scope.split():
                return False, (
                    "This ChatGPT account didn't grant plan usage, so its plan can't run "
                    "agents here."
                )
            if not tokens.id_token:
                return False, "OpenAI did not return an ID token. Try again."
            claims = await self.oauth.verify_id_token(
                tokens.id_token, client_id=client_id, nonce=attempt.nonce
            )
        except ChatGPTOAuthError as exc:
            logger.warning(
                "chatgpt sign-in failed", extra={"error_code": exc.code, "status": exc.status}
            )
            return False, f"Sign-in failed: {exc}"
        async with self.session_factory() as session:
            await ChatGPTService(session, oauth=self.oauth, cipher=self.cipher).save_sign_in(
                attempt.user_id, client_id=client_id, tokens=tokens, claims=claims
            )
        logger.info("chatgpt sign-in completed", extra={"user_id": attempt.user_id})
        if self.on_signed_in is not None:
            try:
                await self.on_signed_in(attempt.user_id)
            except Exception:  # noqa: BLE001 - the sign-in itself succeeded
                logger.warning(
                    "after-sign-in step failed", extra={"user_id": attempt.user_id}, exc_info=True
                )
        return True, "You're signed in with ChatGPT. You can close this tab."

    # --- listener -----------------------------------------------------------------------

    async def _ensure_listening(self) -> None:
        if self._server is not None:
            return
        try:
            self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.port)
        except OSError as exc:
            logger.warning("chatgpt callback port unavailable", extra={"port": self.port})
            raise ServiceUnavailableError(
                f"Port {self.port} on this machine is in use (the Codex CLI uses it for its own "
                "sign-in). Close that sign-in and try again."
            ) from exc
        logger.info("chatgpt sign-in listener started", extra={"port": self.port})

    def _schedule_expiry(self) -> None:
        if self._expiry is not None:
            self._expiry.cancel()
        loop = asyncio.get_running_loop()
        self._expiry = loop.call_later(
            ATTEMPT_TTL_SECONDS + 1, lambda: loop.create_task(self._stop_if_idle())
        )

    async def _stop_if_idle(self) -> None:
        async with self._lock:
            self._purge_expired()
            if self._attempts or self._server is None:
                return
            server, self._server = self._server, None
            if self._expiry is not None:
                self._expiry.cancel()
                self._expiry = None
        server.close()
        logger.info("chatgpt sign-in listener stopped")

    async def shutdown(self) -> None:
        self._attempts.clear()
        await self._stop_if_idle()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        status, body = 404, _page("Not found", "Nothing to see here.", ok=False)
        try:
            line = await asyncio.wait_for(reader.readline(), _READ_TIMEOUT_SECONDS)
            while True:  # skip the headers
                header = await asyncio.wait_for(reader.readline(), _READ_TIMEOUT_SECONDS)
                if header in (b"\r\n", b"\n", b""):
                    break
            parts = line[:_MAX_REQUEST_LINE].decode("latin-1").split(" ")
            if len(parts) >= 2 and parts[0] == "GET":
                target = urlsplit(parts[1])
                if target.path == oauth.CALLBACK_PATH:
                    ok, message = await self.complete(dict(parse_qsl(target.query)))
                    status = 200 if ok else 400
                    body = _page(
                        "Signed in with ChatGPT" if ok else "Sign-in didn't finish", message, ok=ok
                    )
        except (TimeoutError, ConnectionError, ValueError):
            status, body = 400, _page("Bad request", "The request could not be read.", ok=False)
        except Exception:  # noqa: BLE001 - never leave the browser hanging
            logger.exception("chatgpt sign-in callback failed")
            status = 500
            body = _page("Sign-in failed", "Something went wrong. Try again.", ok=False)
        reason = _REASONS[status]
        payload = body.encode()
        writer.write(
            f"HTTP/1.1 {status} {reason}\r\nContent-Type: text/html; charset=utf-8\r\n"
            f"Content-Length: {len(payload)}\r\nCache-Control: no-store\r\n"
            "Referrer-Policy: no-referrer\r\nConnection: close\r\n\r\n".encode()
            + payload
        )
        try:
            await writer.drain()
        finally:
            writer.close()


def _page(title: str, message: str, *, ok: bool) -> str:
    color = "#17806d" if ok else "#b4372b"
    return (
        "<!doctype html><html lang=en><meta charset=utf-8>"
        f"<title>{html.escape(title)}</title>"
        "<body style=\"font-family:system-ui,sans-serif;display:grid;place-items:center;"
        "min-height:90vh;margin:0;background:#f3f3f1;color:#1d1d1b\">"
        "<main style=\"max-width:28rem;padding:2rem;text-align:center\">"
        f"<h1 style=\"font-size:1.25rem;color:{color}\">{html.escape(title)}</h1>"
        f"<p>{html.escape(message)}</p></main></body></html>"
    )
