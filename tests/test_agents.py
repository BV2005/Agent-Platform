import asyncio
from datetime import datetime

import pytest
from httpx import AsyncClient

from app.repositories.modelcatalog import ModelCatalogRepository
from tests.conftest import agent_payload, create_agent, create_task, set_task_status

AGENTS = "/api/v1/agents"


async def test_create_and_get_agent(client: AsyncClient, alice):
    created = await create_agent(client, alice, provider="  Anthropic ")
    assert created["provider"] == "anthropic"  # trimmed + lower-cased
    assert created["config"] == {"max_tokens": 2048}
    assert created["created_at"] and created["updated_at"]

    fetched = await client.get(f"{AGENTS}/{created['id']}", headers=alice)
    assert fetched.status_code == 200
    assert fetched.json() == created


async def test_agent_user_id_comes_from_token_not_client(client: AsyncClient, alice, bob):
    me = (await client.get("/api/v1/users/me", headers=alice)).json()
    resp = await client.post(AGENTS, json=agent_payload(user_id=999), headers=alice)
    assert resp.status_code == 422  # unknown field rejected
    created = await create_agent(client, alice)
    assert created["user_id"] == me["id"]


async def test_agent_validation(client: AsyncClient, alice):
    bad_payloads = [
        agent_payload(name=""),
        agent_payload(name="   "),
        agent_payload(provider=""),
        agent_payload(model=""),
        agent_payload(name="x" * 121),
        agent_payload(config={"temperature": 5}),
        agent_payload(config={"max_tokens": 0}),
        agent_payload(config={"top_p": 1.5}),
        agent_payload(config={"stop_sequences": ["a"] * 9}),
        agent_payload(config="not-an-object"),
        {k: v for k, v in agent_payload().items() if k != "model"},
    ]
    for payload in bad_payloads:
        resp = await client.post(AGENTS, json=payload, headers=alice)
        assert resp.status_code == 422, payload


async def test_agent_config_keeps_custom_keys_and_defaults_to_empty(client: AsyncClient, alice):
    # Custom keys are kept when the model has a rule for them ("p"/"m" in the test catalog).
    custom = await create_agent(
        client,
        alice,
        provider="p",
        model="m",
        config={"temperature": 1, "seed": 7, "tools_hint": ["a"]},
    )
    assert custom["config"] == {"temperature": 1.0, "seed": 7, "tools_hint": ["a"]}

    minimal = await client.post(
        AGENTS, json={"name": "min", "provider": "openai", "model": "gpt-4o"}, headers=alice
    )
    assert minimal.status_code == 201
    assert minimal.json()["config"] == {} and minimal.json()["description"] is None

    # Unknown models and unsupported parameters for restricted models are rejected (422).
    unknown = await client.post(
        AGENTS, json={"name": "bad", "provider": "openai", "model": "gpt"}, headers=alice
    )
    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "unprocessable"

    unsupported = await client.post(
        AGENTS,
        json=agent_payload(config={"temperature": 0.2, "max_tokens": 2048}),
        headers=alice,
    )
    assert unsupported.status_code == 422
    assert unsupported.json()["error"]["code"] == "unprocessable"


async def test_list_agents_paginated_newest_first(client: AsyncClient, alice):
    for i in range(5):
        await create_agent(client, alice, name=f"a{i}")
    first = (await client.get(f"{AGENTS}?limit=2", headers=alice)).json()
    assert first["total"] == 5
    assert [a["name"] for a in first["items"]] == ["a4", "a3"]
    last = (await client.get(f"{AGENTS}?limit=2&offset=4", headers=alice)).json()
    assert [a["name"] for a in last["items"]] == ["a0"]
    empty = (await client.get(f"{AGENTS}?offset=50", headers=alice)).json()
    assert empty["items"] == [] and empty["total"] == 5


async def test_patch_agent_is_partial_and_bumps_updated_at(client: AsyncClient, alice):
    agent = await create_agent(client, alice)
    resp = await client.patch(
        f"{AGENTS}/{agent['id']}", json={"model": "claude-opus-4-6"}, headers=alice
    )
    assert resp.status_code == 200
    updated = resp.json()
    assert updated["model"] == "claude-opus-4-6"
    assert updated["name"] == agent["name"] and updated["config"] == agent["config"]
    assert updated["created_at"] == agent["created_at"]
    assert updated["updated_at"] > agent["updated_at"]


async def test_patch_agent_config_merges_and_nullable_fields(client: AsyncClient, alice):
    agent = await create_agent(
        client,
        alice,
        provider="openai",
        model="gpt-4o",
        config={"temperature": 0.2, "max_tokens": 2048},
    )
    url = f"{AGENTS}/{agent['id']}"
    resp = await client.patch(
        url, json={"config": {"top_p": 0.9}, "description": None}, headers=alice
    )
    assert resp.status_code == 200
    assert resp.json()["config"] == {"temperature": 0.2, "top_p": 0.9, "max_tokens": 2048}
    assert resp.json()["description"] is None
    for payload in [
        {"name": None},
        {"provider": None},
        {"model": None},
        {"config": None},
        {"config": {"temperature": -1}},
        {"provider": "anthropic", "model": "claude-sonnet-4-6"},  # existing temp/top_p unsupported
        {"model": "unknown-model"},
    ]:
        assert (await client.patch(url, json=payload, headers=alice)).status_code == 422, payload


async def test_delete_agent_keeps_tasks_unassigned(client: AsyncClient, alice):
    agent = await create_agent(client, alice)
    task = await create_task(client, alice, agent_id=agent["id"])

    assert (await client.delete(f"{AGENTS}/{agent['id']}", headers=alice)).status_code == 204
    assert (await client.get(f"{AGENTS}/{agent['id']}", headers=alice)).status_code == 404

    kept = await client.get(f"/api/v1/tasks/{task['id']}", headers=alice)
    assert kept.status_code == 200
    assert kept.json()["agent_id"] is None


async def test_update_with_the_current_version_succeeds(client: AsyncClient, alice):
    agent = await create_agent(client, alice)
    url = f"{AGENTS}/{agent['id']}"

    resp = await client.patch(
        url, json={"name": "Renamed", "expected_updated_at": agent["updated_at"]}, headers=alice
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["name"] == "Renamed"
    assert resp.json()["updated_at"] != agent["updated_at"]  # a new version


async def test_update_from_a_stale_version_is_refused_and_changes_nothing(
    client: AsyncClient, alice
):
    # Two editor tabs load the same version; the second save must not overwrite the first.
    agent = await create_agent(client, alice)
    url = f"{AGENTS}/{agent['id']}"
    loaded = agent["updated_at"]
    first = await client.patch(
        url, json={"system_prompt": "Tab 2", "expected_updated_at": loaded}, headers=alice
    )
    assert first.status_code == 200

    stale = await client.patch(
        url, json={"name": "Tab 1", "expected_updated_at": loaded}, headers=alice
    )

    assert stale.status_code == 409
    assert "changed after you loaded it" in stale.json()["error"]["message"]
    now = (await client.get(url, headers=alice)).json()
    assert (now["name"], now["system_prompt"]) == (agent["name"], "Tab 2")


async def test_update_without_a_version_is_unconditional(client: AsyncClient, alice):
    agent = await create_agent(client, alice)
    url = f"{AGENTS}/{agent['id']}"
    assert (await client.patch(url, json={"name": "A"}, headers=alice)).status_code == 200
    assert (await client.patch(url, json={"name": "B"}, headers=alice)).status_code == 200


async def test_a_version_without_a_timezone_is_taken_as_utc(client: AsyncClient, alice):
    agent = await create_agent(client, alice)
    naive = datetime.fromisoformat(agent["updated_at"]).replace(tzinfo=None).isoformat()

    resp = await client.patch(
        f"{AGENTS}/{agent['id']}", json={"name": "N", "expected_updated_at": naive}, headers=alice
    )

    assert resp.status_code == 200, resp.text


async def test_overlapping_partial_updates_both_apply(
    client: AsyncClient, alice, monkeypatch: pytest.MonkeyPatch
):
    """Two PATCHes changing different config keys at once: neither change may be lost."""
    agent = await create_agent(client, alice, provider="p", model="m", config={})
    url = f"{AGENTS}/{agent['id']}"
    first_inside, release = asyncio.Event(), asyncio.Event()
    get_model = ModelCatalogRepository.get_model

    async def first_one_pauses(self, *args, **kwargs):
        if not first_inside.is_set():
            first_inside.set()
            await release.wait()  # request A is mid-update, holding the agent's row lock
        return await get_model(self, *args, **kwargs)

    monkeypatch.setattr(ModelCatalogRepository, "get_model", first_one_pauses)
    a = asyncio.create_task(client.patch(url, json={"config": {"temperature": 0.2}}, headers=alice))
    b = None
    try:
        await asyncio.wait_for(first_inside.wait(), timeout=5)
        b = asyncio.create_task(client.patch(url, json={"config": {"top_p": 0.5}}, headers=alice))
        await asyncio.sleep(0.3)
        assert not b.done()  # B waits for A's commit instead of merging into the same old config
    finally:
        # Always let A finish: a request left paused keeps its transaction open, and the
        # table cleanup after the test would wait for it forever.
        release.set()
        pending = [t for t in (a, b) if t is not None]
        responses = await asyncio.wait_for(asyncio.gather(*pending), timeout=5)

    assert [r.status_code for r in responses] == [200, 200]
    config = (await client.get(url, headers=alice)).json()["config"]
    assert (config["temperature"], config["top_p"]) == (0.2, 0.5)


async def test_unknown_and_invalid_ids(client: AsyncClient, alice):
    assert (await client.get(f"{AGENTS}/424242", headers=alice)).status_code == 404
    assert (await client.get(f"{AGENTS}/0", headers=alice)).status_code == 422
    assert (await client.get(f"{AGENTS}/abc", headers=alice)).status_code == 422
    assert (await client.get(f"{AGENTS}/99999999999", headers=alice)).status_code == 422
    assert (await client.delete(f"{AGENTS}/424242", headers=alice)).status_code == 404


async def test_agent_tasks_endpoint(client: AsyncClient, alice, session_factory):
    agent = await create_agent(client, alice)
    other = await create_agent(client, alice, name="other")
    await create_task(client, alice, name="t1", agent_id=agent["id"])
    t2 = await create_task(client, alice, name="t2", agent_id=agent["id"])
    await set_task_status(session_factory, t2["id"], "completed")
    await create_task(client, alice, name="t3", agent_id=other["id"])
    await create_task(client, alice, name="unassigned")

    resp = (await client.get(f"{AGENTS}/{agent['id']}/tasks", headers=alice)).json()
    assert resp["total"] == 2 and {t["name"] for t in resp["items"]} == {"t1", "t2"}
    done = (
        await client.get(f"{AGENTS}/{agent['id']}/tasks?status=completed", headers=alice)
    ).json()
    assert [t["name"] for t in done["items"]] == ["t2"]
    assert (
        await client.get(f"{AGENTS}/{agent['id']}/tasks?status=bogus", headers=alice)
    ).status_code == 422


async def test_status_and_output_do_not_imply_execution(client: AsyncClient, alice):
    agent = await create_agent(client, alice)
    status = (await client.get(f"{AGENTS}/{agent['id']}/status", headers=alice)).json()
    assert status == {
        "agent_id": agent["id"],
        "status": "unavailable",
        "execution_enabled": False,
        "message": status["message"],
    }
    output = (await client.get(f"{AGENTS}/{agent['id']}/output", headers=alice)).json()
    assert output["available"] is False and output["output"] is None
    assert (await client.get(f"{AGENTS}/31337/status", headers=alice)).status_code == 404
    assert (await client.get(f"{AGENTS}/31337/output", headers=alice)).status_code == 404
