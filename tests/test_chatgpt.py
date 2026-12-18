"""Sign in with ChatGPT: OAuth client, sign-in listener, token storage and refresh, the
OpenAI adapter's ChatGPT path, and ChatGPT-plan models in the catalog.

OpenAI is replaced by an in-process fake (httpx.MockTransport) that signs ID tokens with a
key generated for the test, so every check runs end to end without the network.
"""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import time
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import AsyncClient
from sqlalchemy import select, text

from app.core.token_crypto import TokenCipher, TokenDecryptionError
from app.db.base import utcnow
from app.engine.exceptions import (
    ChatGPTSignInRequiredError,
    ChatGPTUsageLimitError,
    ProviderAuthenticationError,
    ProviderCredentialUnavailableError,
    ProviderNotConnectedError,
    ProviderResponseError,
    UnsupportedParameterError,
)
from app.engine.model_config import ModelConfigValidator
from app.engine.providers.adapters import openai as openai_adapter
from app.engine.providers.adapters.openai import OpenAIAdapter
from app.engine.providers.registry import ProviderRegistry
from app.harness.default_harness import DefaultHarness
from app.integrations import chatgpt_oauth as oauth
from app.integrations.chatgpt_oauth import ChatGPTOAuthClient, ChatGPTOAuthError
from app.models.chatgpt import ChatGPTConnection
from app.schemas.execution import AgentSnapshot
from app.schemas.providers import ModelInfo, ModelRequest
from app.services.chatgpt import ChatGPTService
from app.services.chatgpt_signin import ChatGPTSignInManager

CLIENT_ID = "oaiapp_test123"
ISSUER = "https://auth.openai.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk() -> dict[str, Any]:
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
    jwk.update(kid="k1", alg="RS256", use="sig")
    return jwk


def _id_token(*, nonce: str, aud: str = CLIENT_ID, sub: str = "user-abc", **extra: Any) -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": aud,
        "sub": sub,
        "email": "qa@example.com",
        "iat": now,
        "exp": now + 3600,
        "nonce": nonce,
        **extra,
    }
    return jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "k1"})


class FakeOpenAI:
    """OpenAI's auth server and models list, as an httpx transport."""

    def __init__(self) -> None:
        self.token_forms: list[dict[str, str]] = []
        self.nonce = ""
        self.scope = oauth.SCOPES
        self.refresh_error: str | None = None
        self.issued = 0
        self.models: list[dict[str, Any]] = [
            {"slug": "gpt-6.1-sol", "display_name": "GPT-6.1 Sol", "visibility": "list"},
            {"slug": "gpt-hidden", "display_name": "Hidden", "visibility": "hide"},
        ]
        self.models_auth: list[str] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == oauth.DISCOVERY_URL:
            return httpx.Response(200, json={"issuer": ISSUER, "jwks_uri": f"{ISSUER}/jwks"})
        if url == f"{ISSUER}/jwks":
            return httpx.Response(200, json={"keys": [_jwk()]})
        if url == oauth.TOKEN_URL:
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_forms.append(form)
            if form["grant_type"] == "refresh_token" and self.refresh_error:
                return httpx.Response(400, json={"error": self.refresh_error})
            self.issued += 1
            return httpx.Response(
                200,
                json={
                    "access_token": f"access-{self.issued}",
                    "refresh_token": f"refresh-{self.issued}",
                    "id_token": _id_token(nonce=self.nonce, aud=form["client_id"]),
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "scope": self.scope,
                },
            )
        if url == oauth.MODELS_URL:
            self.models_auth.append(request.headers["Authorization"])
            return httpx.Response(200, json={"models": self.models})  # the real shape
        return httpx.Response(404)


@pytest.fixture
def fake_openai() -> FakeOpenAI:
    return FakeOpenAI()


@pytest.fixture
def oauth_client(fake_openai: FakeOpenAI) -> ChatGPTOAuthClient:
    return ChatGPTOAuthClient(httpx.AsyncClient(transport=fake_openai.transport()))


@pytest.fixture
def cipher() -> TokenCipher:
    """The test app's own key (TOKEN_ENCRYPTION_KEY in conftest), so values stored here
    decrypt through the routes."""
    from app.core.token_crypto import get_token_cipher

    return get_token_cipher()


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def _user_id(session_factory, email: str = "alice@example.com") -> int:
    async with session_factory() as session:
        return (
            await session.execute(text("SELECT id FROM users WHERE email = :e"), {"e": email})
        ).scalar_one()


async def _connect(session_factory, user_id: int, cipher: TokenCipher, **overrides: Any) -> None:
    """Store a signed-in connection directly."""
    values = {
        "access_token": "access-0",
        "refresh_token": "refresh-0",
        "id_token": "id-0",
        "expires_at": utcnow() + timedelta(hours=1),
    }
    values.update(overrides)
    async with session_factory() as session:
        session.add(
            ChatGPTConnection(
                user_id=user_id,
                account_subject="user-abc",
                account_email="qa@example.com",
                client_id=CLIENT_ID,
                scope=oauth.SCOPES,
                access_token=cipher.encrypt(values["access_token"])
                if values["access_token"]
                else None,
                refresh_token=cipher.encrypt(values["refresh_token"])
                if values["refresh_token"]
                else None,
                id_token=cipher.encrypt(values["id_token"]) if values["id_token"] else None,
                expires_at=values["expires_at"],
            )
        )
        await session.commit()


# ----------------------------------------------------------------------- encryption, URLs


def test_token_cipher_round_trips_and_rejects_another_key(cipher: TokenCipher):
    stored = cipher.encrypt("secret-token")
    assert "secret-token" not in stored
    assert cipher.decrypt(stored) == "secret-token"
    with pytest.raises(TokenDecryptionError):
        TokenCipher(Fernet.generate_key().decode()).decrypt(stored)
    with pytest.raises(ValueError):
        TokenCipher("not-a-fernet-key")


def test_pkce_challenge_is_the_unpadded_sha256_of_the_verifier():
    verifier, challenge = oauth.pkce_pair()
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert challenge == expected.decode() and "=" not in challenge


def test_authorize_url_registers_first_then_reuses_the_issued_client():
    first = parse_qs(
        urlsplit(
            oauth.authorize_url(
                client_id=None,
                host_id="urn:uuid:h",
                port=1455,
                state="s",
                nonce="n",
                code_challenge="c",
            )
        ).query
    )
    assert first["client_id"] == ["dynamic_agent_client"]
    assert first["agent_name_hint"] == ["Agent Platform"]
    assert first["redirect_uri"] == ["http://127.0.0.1:1455/auth/callback"]
    assert first["code_challenge_method"] == ["S256"]
    assert first["resource"] == ["https://api.openai.com/v1"]
    assert "chatgpt.tokens.use.direct" in first["scope"][0].split()
    again = parse_qs(
        urlsplit(
            oauth.authorize_url(
                client_id=CLIENT_ID,
                host_id="urn:uuid:h",
                port=1500,
                state="s",
                nonce="n",
                code_challenge="c",
            )
        ).query
    )
    assert again["client_id"] == [CLIENT_ID] and "agent_name_hint" not in again
    assert again["redirect_uri"] == ["http://127.0.0.1:1500/auth/callback"]


# ----------------------------------------------------------------------------- OAuth client


async def test_code_exchange_sends_the_pkce_verifier_and_resource(oauth_client, fake_openai):
    tokens = await oauth_client.exchange_code(
        client_id=CLIENT_ID, code="code-1", code_verifier="verifier-1", port=1455
    )
    assert tokens.access_token == "access-1" and tokens.refresh_token == "refresh-1"
    assert fake_openai.token_forms[-1] == {
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "code": "code-1",
        "code_verifier": "verifier-1",
        "redirect_uri": "http://127.0.0.1:1455/auth/callback",
        "resource": "https://api.openai.com/v1",
    }


async def test_refresh_errors_say_whether_signing_in_again_is_needed(oauth_client, fake_openai):
    fake_openai.refresh_error = "refresh_token_reused"
    with pytest.raises(ChatGPTOAuthError) as caught:
        await oauth_client.refresh(client_id=CLIENT_ID, refresh_token="r")
    assert caught.value.terminal and caught.value.code == "refresh_token_reused"
    fake_openai.refresh_error = "server_error"
    with pytest.raises(ChatGPTOAuthError) as caught:
        await oauth_client.refresh(client_id=CLIENT_ID, refresh_token="r")
    assert not caught.value.terminal


async def test_id_token_is_verified_against_openais_keys(oauth_client):
    claims = await oauth_client.verify_id_token(
        _id_token(nonce="n1"), client_id=CLIENT_ID, nonce="n1"
    )
    assert claims["sub"] == "user-abc"
    for token, nonce in [
        (_id_token(nonce="other"), "n1"),  # another sign-in's token
        (_id_token(nonce="n1", aud="oaiapp_someone_else"), "n1"),
        (_id_token(nonce="n1", iss="https://evil.example"), "n1"),
    ]:
        with pytest.raises(ChatGPTOAuthError):
            await oauth_client.verify_id_token(token, client_id=CLIENT_ID, nonce=nonce)
    forged = jwt.encode(
        {"sub": "x", "aud": CLIENT_ID, "iss": ISSUER, "iat": 0, "exp": 2**31, "nonce": "n1"},
        rsa.generate_private_key(public_exponent=65537, key_size=2048),
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    with pytest.raises(ChatGPTOAuthError):
        await oauth_client.verify_id_token(forged, client_id=CLIENT_ID, nonce="n1")


async def test_model_list_keeps_every_model_including_hidden_ones(oauth_client, fake_openai):
    models = await oauth_client.list_models("access-9")
    assert [(m.slug, m.display_name) for m in models] == [
        ("gpt-6.1-sol", "GPT-6.1 Sol"),
        ("gpt-hidden", "Hidden"),
    ]
    assert fake_openai.models_auth == ["Bearer access-9"]


# ------------------------------------------------------------------------ browser sign-in


async def _callback(port: int, **params: str) -> httpx.Response:
    async with httpx.AsyncClient() as http:
        return await http.get(f"http://127.0.0.1:{port}/auth/callback", params=params)


async def test_browser_sign_in_stores_encrypted_tokens_and_closes_the_listener(
    alice, session_factory, oauth_client, fake_openai, cipher
):
    user_id = await _user_id(session_factory)
    port = _free_port()
    manager = ChatGPTSignInManager(
        session_factory, oauth_client=oauth_client, cipher=cipher, port=port
    )
    url = await manager.start(user_id)
    params = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert params["client_id"] == "dynamic_agent_client"
    assert params["ext_agent_host_id"].startswith("urn:uuid:")
    assert manager.listening and manager.attempt_state(user_id) == ("pending", None)
    fake_openai.nonce = params["nonce"]

    page = await _callback(port, code="code-1", state=params["state"], client_id=CLIENT_ID)

    assert page.status_code == 200 and "signed in with ChatGPT" in page.text
    assert fake_openai.token_forms[-1]["code_verifier"]  # PKCE verifier sent
    assert not manager.listening  # closed once no sign-in is pending
    assert manager.attempt_state(user_id) == ("idle", None)
    async with session_factory() as session:
        row = (await session.execute(select(ChatGPTConnection))).scalar_one()
    assert row.user_id == user_id and row.client_id == CLIENT_ID
    assert row.account_email == "qa@example.com"
    assert row.access_token != "access-1" and cipher.decrypt(row.access_token) == "access-1"
    assert cipher.decrypt(row.refresh_token) == "refresh-1"

    # Signing in again re-authorizes the issued client, and keeps the same host ID.
    again = {k: v[0] for k, v in parse_qs(urlsplit(await manager.start(user_id)).query).items()}
    assert again["client_id"] == CLIENT_ID
    assert again["ext_agent_host_id"] == params["ext_agent_host_id"]
    await manager.shutdown()


@pytest.mark.parametrize(
    ("callback", "expected"),
    [
        ({"error": "access_denied"}, "cancelled"),
        ({"code": "c"}, "did not finish registering"),  # no issued client id
        ({"code": "c", "client_id": CLIENT_ID, "scope_off": "1"}, "didn't grant plan usage"),
    ],
)
async def test_failed_sign_ins_are_reported_and_store_nothing(
    alice, session_factory, oauth_client, fake_openai, cipher, callback, expected
):
    user_id = await _user_id(session_factory)
    port = _free_port()
    manager = ChatGPTSignInManager(
        session_factory, oauth_client=oauth_client, cipher=cipher, port=port
    )
    params = {k: v[0] for k, v in parse_qs(urlsplit(await manager.start(user_id)).query).items()}
    fake_openai.nonce = params["nonce"]
    if callback.pop("scope_off", None):
        fake_openai.scope = "openid profile email"
    page = await _callback(port, state=params["state"], **callback)
    assert page.status_code == 400
    state, message = manager.attempt_state(user_id)
    assert state == "failed" and expected in message
    async with session_factory() as session:
        assert (await session.execute(select(ChatGPTConnection))).first() is None
    await manager.shutdown()


async def test_a_callback_for_an_unknown_attempt_is_refused(session_factory, oauth_client, cipher):
    port = _free_port()
    manager = ChatGPTSignInManager(
        session_factory, oauth_client=oauth_client, cipher=cipher, port=port
    )
    ok, message = await manager.complete({"state": "forged", "code": "c"})
    assert not ok and "no longer valid" in message


async def test_sign_in_needs_the_encryption_key(session_factory, oauth_client):
    manager = ChatGPTSignInManager(session_factory, oauth_client=oauth_client, cipher=None, port=1)
    with pytest.raises(Exception, match="TOKEN_ENCRYPTION_KEY"):
        await manager.start(1)


async def test_a_busy_callback_port_is_reported(alice, session_factory, oauth_client, cipher):
    user_id = await _user_id(session_factory)
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        manager = ChatGPTSignInManager(
            session_factory, oauth_client=oauth_client, cipher=cipher, port=busy.getsockname()[1]
        )
        with pytest.raises(Exception, match="in use"):
            await manager.start(user_id)


# --------------------------------------------------------------------- tokens and refresh


async def test_access_token_is_returned_while_fresh_and_refreshed_near_expiry(
    alice, session_factory, oauth_client, fake_openai, cipher
):
    user_id = await _user_id(session_factory)
    await _connect(session_factory, user_id, cipher)
    async with session_factory() as session:
        assert (
            await ChatGPTService(session, oauth=oauth_client, cipher=cipher).access_token(user_id)
            == "access-0"
        )
    assert fake_openai.token_forms == []

    async with session_factory() as session:
        await session.execute(text("UPDATE chatgpt_connections SET expires_at = now()"))
        await session.commit()
    async with session_factory() as session:
        token = await ChatGPTService(session, oauth=oauth_client, cipher=cipher).access_token(
            user_id
        )
        await session.commit()
    assert token == "access-1"
    assert fake_openai.token_forms[-1] == {
        "grant_type": "refresh_token",
        "client_id": CLIENT_ID,
        "refresh_token": "refresh-0",
        "resource": "https://api.openai.com/v1",
    }
    async with session_factory() as session:
        row = (await session.execute(select(ChatGPTConnection))).scalar_one()
    assert cipher.decrypt(row.refresh_token) == "refresh-1"  # rotated together
    assert row.expires_at > utcnow() + timedelta(minutes=50)


async def test_a_dead_refresh_token_clears_the_sign_in(
    alice, session_factory, oauth_client, fake_openai, cipher
):
    user_id = await _user_id(session_factory)
    await _connect(session_factory, user_id, cipher, expires_at=utcnow())
    fake_openai.refresh_error = "invalid_grant"
    async with session_factory() as session:
        with pytest.raises(ChatGPTSignInRequiredError, match="expired"):
            await ChatGPTService(session, oauth=oauth_client, cipher=cipher).access_token(user_id)
        await session.rollback()  # the clearing was committed on its own
    async with session_factory() as session:
        row = (await session.execute(select(ChatGPTConnection))).scalar_one()
    assert row.access_token is None and row.refresh_token is None
    assert row.client_id == CLIENT_ID  # the registration is kept for signing in again


async def test_no_connection_or_no_key_means_no_token(alice, session_factory, oauth_client, cipher):
    user_id = await _user_id(session_factory)
    async with session_factory() as session:
        with pytest.raises(ChatGPTSignInRequiredError):
            await ChatGPTService(session, oauth=oauth_client, cipher=cipher).access_token(user_id)
        with pytest.raises(ProviderCredentialUnavailableError, match="TOKEN_ENCRYPTION_KEY"):
            await ChatGPTService(session, oauth=oauth_client, cipher=None).access_token(user_id)


# -------------------------------------------------------------------- the ChatGPT adapter


class _Stream:
    def __init__(self, events: list[Any]) -> None:
        self.events = events
        self.response = SimpleNamespace(headers={"x-request-id": "req_1"})

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for event in self.events:
            yield event


class _FakeClient:
    instances: list[_FakeClient] = []

    def __init__(self, **options: Any) -> None:
        self.options = options
        self.calls: list[dict[str, Any]] = []
        self.closed = False
        self.events: list[Any] = []
        self.responses = SimpleNamespace(create=self._create)
        _FakeClient.instances.append(self)

    async def _create(self, **kwargs: Any) -> _Stream:
        self.calls.append(kwargs)
        return _Stream(_FakeClient.next_events)

    async def close(self) -> None:
        self.closed = True

    async def __aenter__(self) -> _FakeClient:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()


def _done(status: str = "completed", text: str = "Hello!", reason: str | None = None) -> Any:
    response = SimpleNamespace(
        model="gpt-6.1-sol",
        output_text=text,
        status=status,
        usage=SimpleNamespace(input_tokens=12, output_tokens=3),
        incomplete_details=SimpleNamespace(reason=reason) if reason else None,
    )
    return SimpleNamespace(type=f"response.{status}", response=response)


@pytest.fixture
def fake_sdk(monkeypatch):
    _FakeClient.instances = []
    _FakeClient.next_events = [_done()]
    monkeypatch.setattr(openai_adapter, "AsyncOpenAI", _FakeClient)
    return _FakeClient


def _chatgpt_request(**overrides: Any) -> ModelRequest:
    values = dict(
        provider_name="openai",
        model_name="gpt-6.1-sol",
        system_prompt="Be brief.",
        task_prompt="Say hi",
        max_tokens=8192,
        credential="chatgpt",
        access_token="tok-user-1",
    )
    values.update(overrides)
    return ModelRequest(**values)


async def test_chatgpt_requests_stream_unstored_with_the_users_token(fake_sdk):
    adapter = OpenAIAdapter()
    response = await adapter.generate_response(_chatgpt_request())
    client = fake_sdk.instances[-1]
    assert client.options["api_key"] == "tok-user-1" and client.closed
    call = client.calls[-1]
    assert call["store"] is False and call["stream"] is True
    assert call["instructions"] == "Be brief."
    assert call["input"] == [{"role": "user", "content": "Say hi"}]
    assert not {"max_output_tokens", "temperature", "top_p", "max_tokens"} & set(call)
    assert (response.task_output, response.stop_reason) == ("Hello!", "end_turn")
    assert (response.input_tokens, response.output_tokens) == (12, 3)
    assert response.provider_request_id == "req_1"


async def test_chatgpt_failures_and_incomplete_streams_are_not_successes(fake_sdk):
    adapter = OpenAIAdapter()
    failed = SimpleNamespace(
        type="response.failed",
        response=SimpleNamespace(
            error=SimpleNamespace(code="subscription_sharing_usage_limit_exceeded", message="limit")
        ),
    )
    fake_sdk.next_events = [failed]
    with pytest.raises(ChatGPTUsageLimitError) as caught:
        await adapter.generate_response(_chatgpt_request())
    assert "chatgpt.com/settings/usage" in str(caught.value)

    fake_sdk.next_events = []  # stream ended without response.completed
    with pytest.raises(ProviderResponseError):
        await adapter.generate_response(_chatgpt_request())

    fake_sdk.next_events = [_done("incomplete", "Hel", reason="max_output_tokens")]
    response = await adapter.generate_response(_chatgpt_request())
    assert response.stop_reason == "max_tokens"


async def test_openai_runs_need_the_users_token_or_key(fake_sdk):
    with pytest.raises(ChatGPTSignInRequiredError):
        await OpenAIAdapter().generate_response(_chatgpt_request(access_token=None))
    with pytest.raises(ProviderNotConnectedError):
        await OpenAIAdapter().generate_response(
            _chatgpt_request(credential="api_key", access_token=None)
        )
    assert OpenAIAdapter().credentials == {"api_key", "chatgpt"}


async def test_api_key_runs_use_the_users_own_key(fake_sdk):
    fake_sdk.instances = []

    async def create(**kwargs: Any) -> Any:
        return SimpleNamespace(
            model="gpt-4o",
            choices=[SimpleNamespace(message=SimpleNamespace(content="hi"), finish_reason="stop")],
            usage=None,
        )

    adapter = OpenAIAdapter()
    original = adapter.user_client

    def user_client(api_key: str):
        client = original(api_key)
        client.chat = SimpleNamespace(completions=SimpleNamespace(create=create))
        return client

    adapter.user_client = user_client  # type: ignore[method-assign]
    request = _chatgpt_request(
        credential="api_key", access_token="sk-user-key", model_name="gpt-4o"
    )
    response = await adapter.generate_response(request)
    assert response.task_output == "hi"
    client = fake_sdk.instances[-1]
    assert client.options["api_key"] == "sk-user-key" and client.closed


def test_the_users_token_never_appears_in_dumps_or_reprs():
    request = _chatgpt_request()
    assert "tok-user-1" not in repr(request) and "tok-user-1" not in request.model_dump_json()
    snapshot = AgentSnapshot(name="a", provider="openai", model="m", access_token="tok-user-1")
    assert "tok-user-1" not in repr(snapshot) and "tok-user-1" not in snapshot.model_dump_json()


def test_harness_sends_chatgpt_runs_with_the_owners_token():
    info = ModelInfo(provider_name="openai", model_name="gpt-6.1-sol", access="chatgpt")
    harness = DefaultHarness(ProviderRegistry(), {(1, "openai", "gpt-6.1-sol", "chatgpt"): info})
    agent = AgentSnapshot(
        name="a",
        provider="openai",
        model="gpt-6.1-sol",
        owner_id=1,
        openai_auth="chatgpt",
        access_token="tok-user-1",
    )
    request = harness.model_request_constructor("hi", agent)
    assert request.credential == "chatgpt"
    assert request.access_token.get_secret_value() == "tok-user-1"
    # The same model id as an API model is a different catalog row: not used for this run.
    with pytest.raises(Exception, match="not in"):
        harness.model_request_constructor("hi", agent.model_copy(update={"openai_auth": "api_key"}))


def test_chatgpt_models_take_no_output_limit():
    info = ModelInfo(provider_name="openai", model_name="gpt-6.1-sol", access="chatgpt")
    with pytest.raises(UnsupportedParameterError, match="ChatGPT plan"):
        ModelConfigValidator().validate({"max_tokens": 100}, info)
    ModelConfigValidator().validate({}, info)


# ------------------------------------------------------- connecting OpenAI (Models page)

MODELS = "/api/v1/models"
PROVIDERS = "/api/v1/providers"


class _FakeOpenAI:
    """Stands in for the OpenAI adapter when checking keys and listing models."""

    credentials = frozenset({"api_key", "chatgpt"})

    def __init__(self, models: list[dict[str, Any]] | None = None) -> None:
        self.models = models if models is not None else [{"id": "gpt-5"}, {"id": "whisper-1"}]
        self.listed_with: list[str] = []
        self.bad_keys: set[str] = set()

    async def list_models(self, api_key: str) -> list[dict[str, Any]]:
        self.listed_with.append(api_key)
        if api_key in self.bad_keys:
            raise ProviderAuthenticationError("openai")
        return self.models

    async def close(self) -> None:
        return None


def _install_openai(client: AsyncClient, oauth_client: ChatGPTOAuthClient, adapter=None):
    state = client._transport.app.state  # type: ignore[attr-defined]
    registry = ProviderRegistry()
    registry.providers["openai"] = adapter or OpenAIAdapter()
    state.provider_registry = registry
    state.chatgpt_oauth = oauth_client
    return registry


@pytest.fixture
def uninstall(client: AsyncClient):
    yield
    state = client._transport.app.state  # type: ignore[attr-defined]
    for name in ("provider_registry", "chatgpt_oauth"):
        if hasattr(state, name):
            delattr(state, name)


async def _provider(client: AsyncClient, headers) -> dict[str, Any]:
    resp = await client.get(PROVIDERS, headers=headers)
    assert resp.status_code == 200, resp.text
    providers = resp.json()
    assert [p["name"] for p in providers] == ["openai"]  # the only provider for now
    return providers[0]


async def test_a_new_user_starts_not_connected(client, make_user):
    newcomer = await make_user("new@example.com", catalog=False)
    status = await _provider(client, newcomer)
    assert status["state"] == "not_connected" and status["method"] is None
    assert status["label"] == "OpenAI" and status["agents"] == []
    assert (await client.get(MODELS, headers=newcomer)).json() == []


async def test_connecting_with_an_api_key_checks_it_and_retrieves_models(
    client, make_user, oauth_client, uninstall
):
    newcomer = await make_user("new@example.com", catalog=False)
    adapter = _FakeOpenAI()
    _install_openai(client, oauth_client, adapter)
    adapter.bad_keys.add("sk-wrong-key-1")

    bad = await client.put(
        f"{PROVIDERS}/openai/api-key", json={"api_key": "sk-wrong-key-1"}, headers=newcomer
    )
    assert bad.status_code == 422 and "rejected this API key" in bad.text
    assert (await _provider(client, newcomer))["state"] == "not_connected"

    resp = await client.put(
        f"{PROVIDERS}/openai/api-key", json={"api_key": " sk-good-key-9876 "}, headers=newcomer
    )
    assert resp.status_code == 200, resp.text
    status = resp.json()
    assert (status["state"], status["method"]) == ("connected", "api_key")
    assert status["key_hint"] == "9876"
    assert "sk-good-key-9876" not in resp.text
    assert adapter.listed_with[-1] == "sk-good-key-9876"  # the sync used the user's own key
    models = (await client.get(MODELS, headers=newcomer)).json()
    assert [(m["model"], m["access"], m["provider_configured"]) for m in models] == [
        ("gpt-5", "api", True)  # whisper-1 is not a chat model
    ]


async def test_a_saved_key_is_stored_encrypted_and_used_for_runs(client, alice, session_factory):
    from app.core.token_crypto import get_token_cipher
    from app.engine.exceptions import ProviderNotConnectedError as NotConnected
    from app.services.provider_connection import ProviderConnectionService
    from tests.conftest import TEST_API_KEY

    user_id = await _user_id(session_factory)
    async with session_factory() as session:
        stored = (
            await session.execute(text("SELECT api_key FROM provider_credentials"))
        ).scalar_one()
        assert TEST_API_KEY not in stored
        service = ProviderConnectionService(session, registry=None, cipher=get_token_cipher())
        assert await service.api_key(user_id) == TEST_API_KEY
        with pytest.raises(NotConnected):
            await service.api_key(user_id + 999)


async def test_sign_in_needs_the_listener(client, alice):
    resp = await client.post(f"{PROVIDERS}/openai/sign-in", headers=alice)
    assert resp.status_code == 503


async def test_only_openai_can_be_connected(client, alice):
    resp = await client.put(
        f"{PROVIDERS}/anthropic/api-key", json={"api_key": "sk-ant-12345678"}, headers=alice
    )
    assert resp.status_code == 422


async def test_a_finished_sign_in_replaces_the_key_and_retrieves_plan_models(
    client, alice, session_factory, oauth_client, cipher, uninstall
):
    from app.services.provider_connection import after_chatgpt_sign_in

    registry = _install_openai(client, oauth_client)
    user_id = await _user_id(session_factory)
    await _connect(session_factory, user_id, cipher)
    await after_chatgpt_sign_in(
        session_factory, user_id, registry=registry, oauth=oauth_client, cipher=cipher
    )

    status = await _provider(client, alice)
    assert (status["state"], status["method"]) == ("connected", "chatgpt")
    assert status["account_email"] == "qa@example.com" and status["key_hint"] is None
    async with session_factory() as session:
        keys = (await session.execute(text("SELECT count(*) FROM provider_credentials"))).scalar()
    assert keys == 0  # the saved API key was replaced

    listed = (await client.get(MODELS, headers=alice)).json()
    assert [(m["model"], m["access"], m["parameters"]) for m in listed] == [
        ("gpt-6.1-sol", "chatgpt", {}),
        ("gpt-hidden", "chatgpt", {}),  # gpt-4o (an API model) is not listed
    ]

    # Agents can use plan models, but not an output limit, and not hidden API models.
    ok = await client.post(
        "/api/v1/agents",
        json={"name": "a", "provider": "openai", "model": "gpt-6.1-sol"},
        headers=alice,
    )
    assert ok.status_code == 201, ok.text
    limited = await client.post(
        "/api/v1/agents",
        json={
            "name": "b",
            "provider": "openai",
            "model": "gpt-6.1-sol",
            "config": {"max_tokens": 100},
        },
        headers=alice,
    )
    assert limited.status_code == 422 and "ChatGPT plan" in limited.text
    api_model = await client.post(
        "/api/v1/agents", json={"name": "c", "provider": "openai", "model": "gpt-4o"}, headers=alice
    )
    assert api_model.status_code == 422

    # The status lists the agents a disconnect would stop.
    agents = (await _provider(client, alice))["agents"]
    assert [(a["name"], a["model"]) for a in agents] == [("a", "gpt-6.1-sol")]

    # Refresh models works through the sign-in too.
    resp = await client.post(f"{PROVIDERS}/openai/sync", headers=alice)
    assert resp.status_code == 200 and (resp.json()["added"], resp.json()["updated"]) == (0, 2)


async def test_an_expired_sign_in_shows_as_expired(client, alice, session_factory, cipher):
    from app.services.provider_connection import ProviderConnectionService

    user_id = await _user_id(session_factory)
    await _connect(session_factory, user_id, cipher, access_token=None, refresh_token=None)
    async with session_factory() as session:
        await ProviderConnectionService(session, registry=None, cipher=cipher).use_chatgpt(user_id)
    status = await _provider(client, alice)
    assert (status["state"], status["method"]) == ("expired", "chatgpt")
    resp = await client.post(f"{PROVIDERS}/openai/sync", headers=alice)
    assert resp.status_code in (422, 503)


async def test_switching_to_a_key_removes_the_sign_in(
    client, alice, session_factory, oauth_client, cipher, uninstall
):
    from app.services.provider_connection import ProviderConnectionService

    _install_openai(client, oauth_client, _FakeOpenAI())
    user_id = await _user_id(session_factory)
    await _connect(session_factory, user_id, cipher)
    async with session_factory() as session:
        await ProviderConnectionService(session, registry=None, cipher=cipher).use_chatgpt(user_id)

    resp = await client.put(
        f"{PROVIDERS}/openai/api-key", json={"api_key": "sk-new-key-5555"}, headers=alice
    )
    assert resp.status_code == 200, resp.text
    assert (resp.json()["method"], resp.json()["key_hint"]) == ("api_key", "5555")
    async with session_factory() as session:
        query = text("SELECT count(*) FROM chatgpt_connections")
        signed_in = (await session.execute(query)).scalar()
    assert signed_in == 0


async def test_disconnect_deletes_the_key_and_sign_in(client, alice, session_factory, cipher):
    await _connect(session_factory, await _user_id(session_factory), cipher)
    assert (await client.delete(f"{PROVIDERS}/openai/connection", headers=alice)).status_code == 204
    assert (await _provider(client, alice))["state"] == "not_connected"
    assert (await client.get(MODELS, headers=alice)).json() == []
    async with session_factory() as session:
        for table in ("provider_credentials", "chatgpt_connections"):
            count = (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar()
            assert count == 0, table
    resp = await client.post(f"{PROVIDERS}/openai/sync", headers=alice)
    assert resp.status_code in (422, 503)


async def test_openai_auth_is_read_only(client, alice):
    assert (await client.get("/api/v1/users/me", headers=alice)).json()["openai_auth"] == "api_key"
    resp = await client.patch("/api/v1/users/me", json={"openai_auth": "chatgpt"}, headers=alice)
    assert resp.status_code == 422
