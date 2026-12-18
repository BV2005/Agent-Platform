from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

from app.engine.providers.adapters.openai import is_chat_model
from app.services.model_catalog import anthropic_model_info
from tests.conftest import create_agent

MODELS = "/api/v1/models"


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


async def test_models_are_the_connected_providers_only(client: AsyncClient, make_user):
    alice = await make_user("alice@example.com")
    newcomer = await make_user("new@example.com", catalog=False)

    models = await _models(client, alice)
    # Only OpenAI can be connected for now: the Anthropic and test-provider rows are hidden.
    assert list(models) == [("openai", "gpt-4o")]
    gpt = models[("openai", "gpt-4o")]
    assert set(gpt["parameters"]) == {"temperature", "top_p"}
    assert gpt["access"] == "api" and gpt["agents_using"] == 0
    assert gpt["provider_configured"] is True  # connected with the saved API key

    assert await _models(client, newcomer) == {}  # not connected: nothing listed


async def test_models_are_hidden_once_disconnected(client: AsyncClient, alice):
    assert await _models(client, alice)
    resp = await client.delete("/api/v1/providers/openai/connection", headers=alice)
    assert resp.status_code == 204
    assert await _models(client, alice) == {}


async def test_models_can_no_longer_be_added_by_hand(client: AsyncClient, alice):
    resp = await client.post(MODELS, json={"provider": "openai", "model": "x"}, headers=alice)
    assert resp.status_code == 405


# --------------------------------------------------------------------------- edit, delete
async def test_edit_and_delete_a_model(client: AsyncClient, alice):
    model_id = (await _models(client, alice))[("openai", "gpt-4o")]["id"]
    resp = await client.patch(
        f"{MODELS}/{model_id}",
        json={"max_output_tokens": 8_000, "parameters": {"top_p": {"type": "number", "max": 1}}},
        headers=alice,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["max_output_tokens"] == 8_000
    assert set(resp.json()["parameters"]) == {"top_p"}

    assert (await client.delete(f"{MODELS}/{model_id}", headers=alice)).status_code == 204
    assert ("openai", "gpt-4o") not in await _models(client, alice)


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
    model_id = (await _models(client, alice))[("openai", "gpt-4o")]["id"]
    resp = await client.patch(
        f"{MODELS}/{model_id}", json={"parameters": parameters}, headers=alice
    )
    assert resp.status_code == 422


async def test_provider_and_model_id_cannot_be_changed(client: AsyncClient, alice):
    model_id = (await _models(client, alice))[("openai", "gpt-4o")]["id"]
    resp = await client.patch(f"{MODELS}/{model_id}", json={"model": "gpt-5"}, headers=alice)
    assert resp.status_code == 422


async def test_someone_elses_model_is_not_found(client: AsyncClient, alice, bob):
    model_id = (await _models(client, alice))[("openai", "gpt-4o")]["id"]
    assert (await client.patch(f"{MODELS}/{model_id}", json={}, headers=bob)).status_code == 404
    assert (await client.delete(f"{MODELS}/{model_id}", headers=bob)).status_code == 404


async def test_a_model_in_use_cannot_be_deleted(client: AsyncClient, alice):
    agent = await create_agent(client, alice, provider="openai", model="gpt-4o", config={})
    model = (await _models(client, alice))[("openai", "gpt-4o")]
    assert model["agents_using"] == 1

    resp = await client.delete(f"{MODELS}/{model['id']}", headers=alice)
    assert resp.status_code == 409
    assert "1 agent uses this model" in resp.json()["error"]["message"]

    await client.delete(f"/api/v1/agents/{agent['id']}", headers=alice)
    assert (await client.delete(f"{MODELS}/{model['id']}", headers=alice)).status_code == 204


# ------------------------------------------------------------------- agents and rules
async def test_agent_config_is_validated_against_the_owners_rules(client: AsyncClient, alice):
    model_id = (await _models(client, alice))[("openai", "gpt-4o")]["id"]
    rules = {
        "effort": {"type": "choice", "choices": ["low", "high"], "send_as": "reasoning.effort"}
    }
    await client.patch(f"{MODELS}/{model_id}", json={"parameters": rules}, headers=alice)
    base = {"name": "A", "provider": "openai", "model": "gpt-4o"}

    ok = await client.post(
        "/api/v1/agents", json={**base, "config": {"effort": "high"}}, headers=alice
    )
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


# --------------------------------------------------------- Anthropic (code kept, hidden)
def test_anthropic_models_get_starting_rules_from_their_capabilities():
    model = anthropic_model_info(_claude())
    assert model.display_name == "Claude New"
    assert (model.context_window, model.max_output_tokens) == (1_000_000, 128_000)
    assert model.supports_vision is True
    assert model.parameters["effort"].choices == ["low", "medium", "high", "max"]
    # "enabled" needs a token budget, which one choice cannot carry: only adaptive is offered.
    assert model.parameters["thinking"].choices == ["adaptive"]
    assert model.parameters["stop_sequences"].type == "string_list"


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
