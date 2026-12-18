"""HTTP client for Sign in with ChatGPT (OpenAI's "ChatGPT plan usage" for local apps).

Follows https://developers.openai.com/siwc/token-sharing-open-source: an authorization-code
flow with PKCE (S256) to a loopback callback, dynamic client registration on first sign-in,
rotating refresh tokens, and ID tokens verified against OpenAI's published keys. Nothing here
touches the database; ``app.services.chatgpt`` stores what it returns.

Never log tokens, codes or verifiers.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

AUTH_BASE = "https://auth.openai.com"
AUTHORIZE_URL = f"{AUTH_BASE}/api/accounts/authorize"
TOKEN_URL = f"{AUTH_BASE}/api/accounts/oauth/token"
DISCOVERY_URL = f"{AUTH_BASE}/.well-known/openid-configuration"
API_RESOURCE = "https://api.openai.com/v1"
MODELS_URL = f"{API_RESOURCE}/models"

# Identity plus ChatGPT plan usage (refresh tokens, inference against the API resource).
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
PLAN_USAGE_SCOPE = "chatgpt.tokens.use.direct"
# Sent as client_id on a first sign-in; the callback returns the client ID OpenAI issued.
DYNAMIC_CLIENT_ID = "dynamic_agent_client"
APP_NAME = "Agent Platform"
CALLBACK_PATH = "/auth/callback"

# Refresh errors after which the refresh token can never work again: sign in again.
TERMINAL_REFRESH_ERRORS = frozenset(
    {
        "invalid_grant",
        "invalid_refresh_token",
        "token_expired",
        "refresh_token_expired",
        "refresh_token_invalidated",
        "refresh_token_reused",
    }
)
_ID_TOKEN_ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384", "PS256"]
_KEYS_TTL_SECONDS = 3600


def redirect_uri(port: int) -> str:
    # 127.0.0.1, never "localhost": OpenAI matches the loopback address exactly.
    return f"http://127.0.0.1:{port}{CALLBACK_PATH}"


def random_token() -> str:
    return secrets.token_urlsafe(32)


def pkce_pair() -> tuple[str, str]:
    """(verifier, S256 challenge): the challenge is base64url(SHA-256(verifier)), unpadded."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def authorize_url(
    *,
    client_id: str | None,
    host_id: str,
    port: int,
    state: str,
    nonce: str,
    code_challenge: str,
) -> str:
    """The browser URL for one sign-in attempt.

    ``client_id`` None means a first registration: the dynamic client is sent with the app
    name. With a saved client ID the user re-authorizes that registration (and picks the
    account again; no ``id_token_hint`` is sent, so switching accounts stays possible).
    """
    params = {
        "client_id": client_id or DYNAMIC_CLIENT_ID,
        "ext_agent_host_id": host_id,
        "response_type": "code",
        "redirect_uri": redirect_uri(port),
        "scope": SCOPES,
        "resource": API_RESOURCE,
        "state": state,
        "nonce": nonce,
        "code_challenge_method": "S256",
        "code_challenge": code_challenge,
    }
    if client_id is None:
        params["agent_name_hint"] = APP_NAME
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


class ChatGPTOAuthError(Exception):
    """OpenAI refused a token request, or answered with something unusable.

    ``code`` is OpenAI's error code (e.g. ``invalid_grant``) when it sent one. ``terminal`` is
    True when the tokens can never work again and the user has to sign in again.
    """

    def __init__(self, message: str, *, code: str | None = None, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status

    @property
    def terminal(self) -> bool:
        return self.code in TERMINAL_REFRESH_ERRORS


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    refresh_token: str | None
    id_token: str | None
    scope: str
    expires_in: int


@dataclass(frozen=True)
class ChatGPTModel:
    slug: str
    display_name: str | None


class ChatGPTOAuthClient:
    def __init__(self, http: httpx.AsyncClient | None = None, *, timeout: float = 30.0) -> None:
        self._http = http or httpx.AsyncClient(timeout=timeout)
        self._owns_http = http is None
        self._issuer: str | None = None
        self._jwks_uri: str | None = None
        self._keys: dict[str, jwt.PyJWK] = {}
        self._keys_loaded_at = 0.0

    async def close(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    # --- tokens -------------------------------------------------------------------------

    async def _token_request(self, form: dict[str, str]) -> TokenSet:
        try:
            response = await self._http.post(
                TOKEN_URL, data=form, headers={"Accept": "application/json"}
            )
        except httpx.HTTPError as exc:
            raise ChatGPTOAuthError(f"Could not reach OpenAI ({type(exc).__name__}).") from exc
        try:
            body: Any = response.json()
        except ValueError:
            body = {}
        if response.status_code != 200 or not isinstance(body, dict) or "access_token" not in body:
            code = body.get("error") if isinstance(body, dict) else None
            error = body.get("error") if isinstance(body, dict) else None
            if isinstance(error, dict):  # some endpoints nest {"error": {"code": ...}}
                code = error.get("code")
            raise ChatGPTOAuthError(
                f"OpenAI refused the token request (HTTP {response.status_code}).",
                code=code if isinstance(code, str) else None,
                status=response.status_code,
            )
        return TokenSet(
            access_token=str(body["access_token"]),
            refresh_token=body.get("refresh_token"),
            id_token=body.get("id_token"),
            scope=str(body.get("scope") or ""),
            expires_in=int(body.get("expires_in") or 3600),
        )

    async def exchange_code(
        self, *, client_id: str, code: str, code_verifier: str, port: int
    ) -> TokenSet:
        return await self._token_request(
            {
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "code_verifier": code_verifier,
                "redirect_uri": redirect_uri(port),
                "resource": API_RESOURCE,
            }
        )

    async def refresh(self, *, client_id: str, refresh_token: str) -> TokenSet:
        # OpenAI's docs name grant_type=refresh_token but do not list the other fields; these
        # are the standard ones (RFC 6749 section 6) plus the resource the tokens are for.
        return await self._token_request(
            {
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": refresh_token,
                "resource": API_RESOURCE,
            }
        )

    # --- ID token -----------------------------------------------------------------------

    async def _load_keys(self, *, force: bool = False) -> None:
        fresh = time.monotonic() - self._keys_loaded_at < _KEYS_TTL_SECONDS
        if self._keys and fresh and not force:
            return
        try:
            if self._jwks_uri is None or self._issuer is None:
                discovery = (await self._http.get(DISCOVERY_URL)).raise_for_status().json()
                self._issuer = str(discovery["issuer"])
                self._jwks_uri = str(discovery["jwks_uri"])
            jwks = (await self._http.get(self._jwks_uri)).raise_for_status().json()
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ChatGPTOAuthError("Could not load OpenAI's signing keys.") from exc
        keys: dict[str, jwt.PyJWK] = {}
        for entry in jwks.get("keys", []):
            try:
                key = jwt.PyJWK(entry)
            except jwt.PyJWTError:
                continue  # a key type this library cannot use
            if entry.get("kid"):
                keys[str(entry["kid"])] = key
        self._keys, self._keys_loaded_at = keys, time.monotonic()

    async def verify_id_token(self, id_token: str, *, client_id: str, nonce: str) -> dict[str, Any]:
        """The ID token's claims, after checking signature, issuer, audience, expiry and nonce."""
        try:
            kid = jwt.get_unverified_header(id_token).get("kid")
        except jwt.PyJWTError as exc:
            raise ChatGPTOAuthError("OpenAI returned an unreadable ID token.") from exc
        await self._load_keys()
        if kid not in self._keys:
            await self._load_keys(force=True)  # keys may have rotated
        key = self._keys.get(str(kid))
        if key is None:
            raise ChatGPTOAuthError("OpenAI's ID token is signed with an unknown key.")
        try:
            claims: dict[str, Any] = jwt.decode(
                id_token,
                key.key,
                algorithms=_ID_TOKEN_ALGORITHMS,
                audience=client_id,
                issuer=self._issuer,
                options={"require": ["exp", "iat", "sub"]},
                leeway=60,
            )
        except jwt.PyJWTError as exc:
            raise ChatGPTOAuthError(
                f"OpenAI's ID token failed verification ({type(exc).__name__})."
            ) from exc
        if claims.get("nonce") != nonce:
            raise ChatGPTOAuthError("OpenAI's ID token does not belong to this sign-in.")
        return claims

    # --- models -------------------------------------------------------------------------

    async def list_models(self, access_token: str) -> list[ChatGPTModel]:
        """The models the signed-in account may use: GET /v1/models.

        With a ChatGPT token OpenAI returns them under ``models`` (``data`` is accepted too).
        Every model is kept, including those OpenAI marks ``visibility: "hide"``: the user
        chose to see all of them.
        """
        try:
            response = await self._http.get(
                MODELS_URL, headers={"Authorization": f"Bearer {access_token}"}
            )
        except httpx.HTTPError as exc:
            raise ChatGPTOAuthError(f"Could not reach OpenAI ({type(exc).__name__}).") from exc
        if response.status_code != 200:
            raise ChatGPTOAuthError(
                f"OpenAI refused to list models (HTTP {response.status_code}).",
                status=response.status_code,
            )
        body = response.json()
        entries = (body.get("models") or body.get("data") or []) if isinstance(body, dict) else []
        models: list[ChatGPTModel] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            slug = entry.get("slug") or entry.get("id")
            if isinstance(slug, str) and slug:
                name = entry.get("display_name")
                display_name = name if isinstance(name, str) else None
                models.append(ChatGPTModel(slug=slug, display_name=display_name))
        return models
