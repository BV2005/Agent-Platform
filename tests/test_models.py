from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

from app.engine.providers.adapters.openai import is_chat_model
from app.engine.providers.registry import ProviderRegistry
from tests.conftest import create_agent

MODELS = "/api/v1/models"


class _FakeAdapter:
    """Stands in for a provider adapter: only model listing (and credentials) are used."""

    def __init__(self, models: list[dict[str, Any]], credentials=frozenset({"api_key"})) -> None:
        self.models = models
        self.credentials = credentials
        self.listed_with: list[str | None] = []

    async def list_models(self, credential: str | None = None) -> list[dict[str, Any]]:
        self.listed_with.append(credential)
        return self.models


def _install(client: AsyncClient, **adapters: Any) -> ProviderRegistry:
    registry = ProviderRegistry()
    for name, adapter in adapters.items():
        registry.providers[name] = adapter  # type: ignore[assignment]
    client._transport.app.state.provider_registry = registry  # type: ignore[attr-defined]
    return registry


@pytest.fixture
def uninstall(client: AsyncClient):
    yield
    state = client._transport.app.state  # type: ignore[attr-defined]
    if hasattr(state, "provider_registry"):
        del state.provider_registry


def _claude(model_id: str = "claude-new", **overrides: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "id": model_id,
        "display_name": "Claude New",
        "max_input_tokens": 1_000_000,
        "max_tokens": 128_000,
        "capabilities": {
            "image_input": {"supported": True},
            "effort": {
                "low": {"supported": True}, "medium": {"supported": True},
                "high": {"supported": True}, "xhigh": {"supported": False},
                "max": {"supported": True},
            },
            "thinking": {
                "supported": True,
                "types": {"enabled": {"supported": False}, "adaptive": {"supported": True}},
            },
        },
    }
    raw.update(overrides)
    return raw


async def _models(client: AsyncClient, headers) -> dict[tuple[str, str], dict[str, Any]]:
    resp = await client.get(MODELS, headers=headers)
    assert resp.status_code == 200, resp.text
    return {(m["provider"], m["model"]): m for m in resp.json()}


# ------------------------------------------------------------------------------ listing
async def test_models_requires_authentication(client: AsyncClient):
    assert (await client.get(MODELS)).status_code == 401


async def test_each_user_sees_only_their_own_catalog(client: AsyncClient, make_user):
    alice = await make_user("alice@example.com")
    newcomer = await make_user("new@example.com", catalog=False)

    models = await _models(client, alice)
    assert list(models) == sorted(models)  # provider, then model
    gpt = models[("openai", "gpt-4o")]
    assert set(gpt["parameters"]) == {"temperature", "top_p"}
    assert gpt["source"] == "manual"
    assert gpt["agents_using"] == 0
    # The test app has no provider registry (no lifespan), so nothing is configured.
    assert not any(m["provider_configured"] for m in models.values())

    assert await _models(client, newcomer) == {}  # no shared seed models


async def test_models_reports_configured_providers(client: AsyncClient, alice, uninstall):
    _install(client, openai=_FakeAdapter([]))
    models = await _models(client, alice)
    assert models[("openai", "gpt-4o")]["provider_configured"] is True
    assert models[("anthropic", "claude-sonnet-4-6")]["provider_configured"] is False


async def test_providers_lists_credentials(client: AsyncClient, alice, uninstall):
    _install(client, anthropic=_FakeAdapter([], credentials=frozenset({"api_key", "console"})))
    resp = await client.get(f"{MODELS}/providers", headers=alice)
    assert resp.status_code == 200
    by_name = {p["name"]: p for p in resp.json()}
    assert by_name["anthropic"] == {
        "name": "anthropic", "configured": True, "credentials": ["api_key", "console"]
    }
    assert by_name["openai"] == {"name": "openai", "configured": False, "credentials": []}


# ------------------------------------------------------------------------- add and edit
async def test_add_edit_and_delete_a_model(client: AsyncClient, alice):
    payload = {
        "provider": "Anthropic",
        "model": "my-model",
        "display_name": "My model",
        "context_window": 32_000,
        "max_output_tokens": 4_000,
        "parameters": {
            "temperature": {"type": "number", "min": 0, "max": 1},
            "effort": {"type": "choice", "choices": ["low", "high"], "send_as": "output_config.effort"},
        },
    }
    resp = await client.post(MODELS, json=payload, headers=alice)
    assert resp.status_code == 201, resp.text
    created = resp.json()
    assert created["provider"] == "anthropic"  # provider names are lower-cased, like agents'
    assert created["parameters"]["effort"]["send_as"] == "output_config.effort"

    resp = await client.post(MODELS, json=payload, headers=alice)
    assert resp.status_code == 409

    resp = await client.patch(
        f"{MODELS}/{created['id']}",
        json={"max_output_tokens": 8_000, "parameters": {"top_p": {"type": "number", "max": 1}}},
        headers=alice,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["max_output_tokens"] == 8_000
    assert set(resp.json()["parameters"]) == {"top_p"}

    assert (await client.delete(f"{MODELS}/{created['id']}", headers=alice)).status_code == 204
    assert ("anthropic", "my-model") not in await _models(client, alice)


@pytest.mark.parametrize(
    "parameters",
    [
        {"max_tokens": {"type": "integer"}},  # always accepted; needs no rule
        {"temperature": {"type": "number", "min": 2, "max": 1}},
        {"effort": {"type": "choice"}},  # a choice needs choices
        {"stop": {"type": "string", "max_items": 3}},  # max_items is for lists
        {"Bad-Name": {"type": "string"}},
        {"x": {"type": "string", "send_as": "body..x"}},
        {"x": {"type": "unknown"}},
    ],
)
async def test_invalid_parameter_rules_are_rejected(client: AsyncClient, alice, parameters):
    payload = {"provider": "custom", "model": "m2", "parameters": parameters}
    assert (await client.post(MODELS, json=payload, headers=alice)).status_code == 422


async def test_provider_and_model_id_cannot_be_changed(client: AsyncClient, alice):
    model_id = (await _models(client, alice))[("openai", "gpt-4o")]["id"]
    resp = await client.patch(f"{MODELS}/{model_id}", json={"model": "gpt-5"}, headers=alice)
    assert resp.status_code == 422


async def test_someone_elses_model_is_not_found(client: AsyncClient, alice, bob):
    model_id = (await _models(client, alice))[("openai", "gpt-4o")]["id"]
    assert (await client.patch(f"{MODELS}/{model_id}", json={}, headers=bob)).status_code == 404
    assert (await client.delete(f"{MODELS}/{model_id}", headers=bob)).status_code == 404


async def test_a_model_in_use_cannot_be_deleted(client: AsyncClient, alice):
    agent = await create_agent(client, alice)  # anthropic / claude-sonnet-4-6
    model = (await _models(client, alice))[("anthropic", "claude-sonnet-4-6")]
    assert model["agents_using"] == 1

    resp = await client.delete(f"{MODELS}/{model['id']}", headers=alice)
    assert resp.status_code == 409
    assert "1 agent uses this model" in resp.json()["error"]["message"]

    await client.delete(f"/api/v1/agents/{agent['id']}", headers=alice)
    assert (await client.delete(f"{MODELS}/{model['id']}", headers=alice)).status_code == 204


# ------------------------------------------------------------------- agents and rules
async def test_agent_config_is_validated_against_the_owners_rules(client: AsyncClient, alice):
    rules = {"effort": {"type": "choice", "choices": ["low", "high"], "send_as": "output_config.effort"}}
    await client.post(
        MODELS, json={"provider": "anthropic", "model": "claude-x", "parameters": rules}, headers=alice
    )
    base = {"name": "A", "provider": "anthropic", "model": "claude-x"}

    ok = await client.post("/api/v1/agents", json={**base, "config": {"effort": "high"}}, headers=alice)
    assert ok.status_code == 201, ok.text
    wrong_value = await client.post(
        "/api/v1/agents", json={**base, "config": {"effort": "medium"}}, headers=alice
    )
    assert wrong_value.status_code == 422
    no_rule = await client.post(
        "/api/v1/agents", json={**base, "config": {"temperature": 0.5}}, headers=alice
    )
    assert no_rule.status_code == 422


async def test_an_agent_needs_the_model_in_its_owners_catalog(client: AsyncClient, make_user):
    newcomer = await make_user("new@example.com", catalog=False)
    resp = await client.post(
        "/api/v1/agents",
        json={"name": "A", "provider": "openai", "model": "gpt-4o"},
        headers=newcomer,
    )
    assert resp.status_code == 422
    assert "not in your model catalog" in resp.json()["error"]["message"]


# --------------------------------------------------------------------------------- sync
async def test_anthropic_sync_adds_models_with_starting_rules(client: AsyncClient, alice, uninstall):
    adapter = _FakeAdapter([_claude()])
    _install(client, anthropic=adapter)

    resp = await client.post(f"{MODELS}/sync", json={"provider": "anthropic"}, headers=alice)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["added"], body["updated"]) == (1, 0)
    model = body["models"][0]
    assert model["source"] == "discovered"
    assert model["display_name"] == "Claude New"
    assert (model["context_window"], model["max_output_tokens"]) == (1_000_000, 128_000)
    assert model["supports_vision"] is True
    assert model["parameters"]["effort"] == {
        "type": "choice", "choices": ["low", "medium", "high", "max"], "send_as": "output_config.effort"
    }
    # "enabled" needs a token budget, which one choice cannot carry: only adaptive is offered.
    assert model["parameters"]["thinking"]["choices"] == ["adaptive"]
    assert model["parameters"]["stop_sequences"]["type"] == "string_list"
    assert adapter.listed_with == ["api_key"]  # the user's chosen credential


async def test_resync_refreshes_limits_and_keeps_the_users_rules(
    client: AsyncClient, alice, uninstall
):
    adapter = _FakeAdapter([_claude()])
    _install(client, anthropic=adapter)
    first = (await client.post(f"{MODELS}/sync", json={"provider": "anthropic"}, headers=alice)).json()
    model_id = first["models"][0]["id"]
    await client.patch(
        f"{MODELS}/{model_id}",
        json={"parameters": {"temperature": {"type": "number", "max": 1}}},
        headers=alice,
    )

    adapter.models = [_claude(max_tokens=64_000)]
    again = (await client.post(f"{MODELS}/sync", json={"provider": "anthropic"}, headers=alice)).json()

    assert (again["added"], again["updated"]) == (0, 1)
    assert again["models"][0]["max_output_tokens"] == 64_000
    assert set(again["models"][0]["parameters"]) == {"temperature"}


async def test_sync_uses_the_users_chosen_anthropic_credential(
    client: AsyncClient, alice, uninstall
):
    adapter = _FakeAdapter([], credentials=frozenset({"api_key", "console"}))
    _install(client, anthropic=adapter)
    resp = await client.patch("/api/v1/users/me", json={"anthropic_auth": "console"}, headers=alice)
    assert resp.status_code == 200
    assert resp.json()["anthropic_auth"] == "console"

    await client.post(f"{MODELS}/sync", json={"provider": "anthropic"}, headers=alice)

    assert adapter.listed_with == ["console"]


async def test_openai_sync_adds_chat_models_by_id_only(client: AsyncClient, alice, uninstall):
    listed = [{"id": "gpt-5"}, {"id": "o4-mini"}, {"id": "text-embedding-3-large"},
              {"id": "gpt-4o-audio-preview"}, {"id": "dall-e-3"}, {"id": "gpt-4o"}]
    _install(client, openai=_FakeAdapter(listed))

    body = (await client.post(f"{MODELS}/sync", json={"provider": "openai"}, headers=alice)).json()

    assert sorted(m["model"] for m in body["models"]) == ["gpt-4o", "gpt-5", "o4-mini"]
    assert (body["added"], body["updated"]) == (2, 1)  # gpt-4o was already in the catalog
    gpt5 = next(m for m in body["models"] if m["model"] == "gpt-5")
    assert gpt5["parameters"] == {} and gpt5["context_window"] is None


async def test_sync_needs_a_configured_supported_provider(client: AsyncClient, alice, uninstall):
    _install(client)
    unconfigured = await client.post(f"{MODELS}/sync", json={"provider": "openai"}, headers=alice)
    assert unconfigured.status_code == 503
    unsupported = await client.post(f"{MODELS}/sync", json={"provider": "custom"}, headers=alice)
    assert unsupported.status_code == 422


@pytest.mark.parametrize(
    ("model_id", "chat"),
    [("gpt-4o", True), ("gpt-4.1-mini", True), ("o3", True), ("chatgpt-4o-latest", True),
     ("text-embedding-3-small", False), ("whisper-1", False), ("tts-1", False),
     ("gpt-4o-realtime-preview", False), ("gpt-image-1", False), ("omni-moderation-latest", False)],
)
def test_chat_model_filter(model_id, chat):
    assert is_chat_model(model_id) is chat


async def test_anthropic_auth_choice_is_validated(client: AsyncClient, alice):
    me = (await client.get("/api/v1/users/me", headers=alice)).json()
    assert me["anthropic_auth"] == "api_key"
    bad = await client.patch("/api/v1/users/me", json={"anthropic_auth": "pro"}, headers=alice)
    assert bad.status_code == 422
    null = await client.patch("/api/v1/users/me", json={"anthropic_auth": None}, headers=alice)
    assert null.status_code == 422
