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
    ProviderCredentialUnavailableError,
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
            return httpx.Response(200, json={"data": self.models})
        return httpx.Response(404)


@pytest.fixture
def fake_openai() -> FakeOpenAI:
    return FakeOpenAI()


@pytest.fixture
def oauth_client(fake_openai: FakeOpenAI) -> ChatGPTOAuthClient:
    return ChatGPTOAuthClient(httpx.AsyncClient(transport=fake_openai.transport()))


@pytest.fixture
def cipher() -> TokenCipher:
    return TokenCipher(Fernet.generate_key().decode())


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


async def test_model_list_keeps_only_listed_models(oauth_client, fake_openai):
    models = await oauth_client.list_models("access-9")
    assert [(m.slug, m.display_name) for m in models] == [("gpt-6.1-sol", "GPT-6.1 Sol")]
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
    adapter = OpenAIAdapter(chatgpt=True)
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
    adapter = OpenAIAdapter(chatgpt=True)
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


async def test_chatgpt_needs_a_token_and_the_server_feature(fake_sdk):
    with pytest.raises(ChatGPTSignInRequiredError):
        await OpenAIAdapter(chatgpt=True).generate_response(_chatgpt_request(access_token=None))
    with pytest.raises(ProviderCredentialUnavailableError):
        await OpenAIAdapter(api_key="sk-test").generate_response(_chatgpt_request())
    with pytest.raises(ProviderCredentialUnavailableError):
        await OpenAIAdapter(chatgpt=True).generate_response(_chatgpt_request(credential="api_key"))
    assert OpenAIAdapter(api_key="sk-test", chatgpt=True).credentials == {"api_key", "chatgpt"}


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


# ------------------------------------------------------------------- catalog and settings

MODELS = "/api/v1/models"


async def _use_chatgpt(client: AsyncClient, headers) -> None:
    resp = await client.patch("/api/v1/users/me", json={"openai_auth": "chatgpt"}, headers=headers)
    assert resp.status_code == 200 and resp.json()["openai_auth"] == "chatgpt"


def _install_openai(client: AsyncClient, oauth_client: ChatGPTOAuthClient) -> None:
    state = client._transport.app.state  # type: ignore[attr-defined]
    registry = ProviderRegistry()
    registry.providers["openai"] = OpenAIAdapter(chatgpt=True)
    state.provider_registry = registry
    state.chatgpt_oauth = oauth_client


async def test_chatgpt_sync_adds_plan_models_shown_only_with_chatgpt(
    client, alice, session_factory, oauth_client, cipher, monkeypatch
):
    monkeypatch.setattr("app.api.deps.get_token_cipher", lambda: cipher)
    _install_openai(client, oauth_client)
    await _connect(session_factory, await _user_id(session_factory), cipher)
    await _use_chatgpt(client, alice)

    resp = await client.post(f"{MODELS}/sync", json={"provider": "openai"}, headers=alice)
    assert resp.status_code == 200, resp.text
    assert (resp.json()["added"], resp.json()["updated"]) == (1, 0)
    listed = (await client.get(MODELS, headers=alice)).json()
    openai_models = [
        (m["model"], m["access"], m["parameters"]) for m in listed if m["provider"] == "openai"
    ]
    assert openai_models == [("gpt-6.1-sol", "chatgpt", {})]  # gpt-4o (an API model) is hidden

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

    # Hand-added OpenAI models are for the API key only.
    manual = await client.post(MODELS, json={"provider": "openai", "model": "x"}, headers=alice)
    assert manual.status_code == 422 and "Sync" in manual.text

    # Back on the API key, the API models return and the plan model is hidden.
    await client.patch("/api/v1/users/me", json={"openai_auth": "api_key"}, headers=alice)
    names = [
        m["model"]
        for m in (await client.get(MODELS, headers=alice)).json()
        if m["provider"] == "openai"
    ]
    assert names == ["gpt-4o"]


async def test_chatgpt_sync_without_a_sign_in_asks_for_one(
    client, alice, oauth_client, cipher, monkeypatch
):
    monkeypatch.setattr("app.api.deps.get_token_cipher", lambda: cipher)
    _install_openai(client, oauth_client)
    await _use_chatgpt(client, alice)
    resp = await client.post(f"{MODELS}/sync", json={"provider": "openai"}, headers=alice)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "chatgpt_sign_in_required"


async def test_status_and_disconnect(client, alice, session_factory, cipher, monkeypatch):
    monkeypatch.setattr("app.api.deps.get_token_cipher", lambda: cipher)
    status = (await client.get("/api/v1/chatgpt", headers=alice)).json()
    assert status == {
        "available": True,
        "connected": False,
        "needs_sign_in": False,
        "account_email": None,
        "sign_in": {"state": "idle", "message": None},
    }
    await _connect(session_factory, await _user_id(session_factory), cipher)
    status = (await client.get("/api/v1/chatgpt", headers=alice)).json()
    assert status["connected"] and status["account_email"] == "qa@example.com"
    assert "token" not in json.dumps(status).replace("needs_sign_in", "")

    assert (await client.delete("/api/v1/chatgpt", headers=alice)).status_code == 204
    assert not (await client.get("/api/v1/chatgpt", headers=alice)).json()["connected"]


async def test_providers_are_a_fixed_list(client, alice):
    resp = await client.post(MODELS, json={"provider": "acme", "model": "x"}, headers=alice)
    assert resp.status_code == 422
    providers = [p["name"] for p in (await client.get(f"{MODELS}/providers", headers=alice)).json()]
    assert providers == ["anthropic", "openai"]


async def test_openai_auth_is_validated(client, alice):
    assert (await client.get("/api/v1/users/me", headers=alice)).json()["openai_auth"] == "api_key"
    for bad in ("console", None, "oauth"):
        resp = await client.patch("/api/v1/users/me", json={"openai_auth": bad}, headers=alice)
        assert resp.status_code == 422, bad
