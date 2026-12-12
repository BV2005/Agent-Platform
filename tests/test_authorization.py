"""Ownership enforcement and cross-user access prevention."""

import pytest
from httpx import AsyncClient

from tests.conftest import agent_payload, create_agent, create_task

API = "/api/v1"


async def test_other_users_agent_is_invisible_and_immutable(client: AsyncClient, alice, bob):
    agent = await create_agent(client, alice)
    url = f"{API}/agents/{agent['id']}"

    for method, kwargs in [
        ("GET", {}),
        ("PATCH", {"json": {"name": "hijacked"}}),
        ("DELETE", {}),
        ("GET", {"url": f"{url}/status"}),
        ("GET", {"url": f"{url}/output"}),
        ("GET", {"url": f"{url}/tasks"}),
    ]:
        target = kwargs.pop("url", url)
        resp = await client.request(method, target, headers=bob, **kwargs)
        assert resp.status_code == 404, (method, target)
        assert resp.json()["error"]["code"] == "not_found"

    # and alice's agent is exactly as she left it
    mine = (await client.get(url, headers=alice)).json()
    assert mine == agent


async def test_other_users_task_is_invisible_and_immutable(client: AsyncClient, alice, bob):
    task = await create_task(client, alice)
    url = f"{API}/tasks/{task['id']}"
    assert (await client.get(url, headers=bob)).status_code == 404
    assert (await client.patch(url, json={"name": "mine now"}, headers=bob)).status_code == 404
    assert (await client.delete(url, headers=bob)).status_code == 404
    assert (await client.get(url, headers=alice)).json() == task


async def test_missing_and_foreign_resources_look_identical(client: AsyncClient, alice, bob):
    agent = await create_agent(client, alice)
    foreign = await client.get(f"{API}/agents/{agent['id']}", headers=bob)
    missing = await client.get(f"{API}/agents/{agent['id'] + 1000}", headers=bob)
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json()["error"]["message"] == missing.json()["error"]["message"]


async def test_cannot_attach_task_to_someone_elses_agent(client: AsyncClient, alice, bob):
    alices_agent = await create_agent(client, alice)
    resp = await client.post(
        f"{API}/tasks", json={"name": "sneaky", "agent_id": alices_agent["id"]}, headers=bob
    )
    assert resp.status_code == 404

    bobs_task = await create_task(client, bob)
    resp = await client.patch(
        f"{API}/tasks/{bobs_task['id']}", json={"agent_id": alices_agent["id"]}, headers=bob
    )
    assert resp.status_code == 404
    assert (await client.get(f"{API}/tasks/{bobs_task['id']}", headers=bob)).json()[
        "agent_id"
    ] is None


async def test_lists_never_leak_other_users_data(client: AsyncClient, alice, bob):
    agent = await create_agent(client, alice)
    await create_task(client, alice, agent_id=agent["id"])
    for path in [
        "/agents",
        "/tasks",
        "/users/me/agents",
        "/users/me/tasks",
        f"/tasks?agent_id={agent['id']}",
    ]:
        body = (await client.get(f"{API}{path}", headers=bob)).json()
        assert body["total"] == 0 and body["items"] == [], path


async def test_client_supplied_user_id_is_never_trusted(client: AsyncClient, alice, bob):
    bob_id = (await client.get(f"{API}/users/me", headers=bob)).json()["id"]
    assert (
        await client.post(f"{API}/agents", json=agent_payload(user_id=bob_id), headers=alice)
    ).status_code == 422
    assert (
        await client.post(f"{API}/tasks", json={"name": "x", "user_id": bob_id}, headers=alice)
    ).status_code == 422
    # query-string tricks are ignored too
    task = await create_task(client, alice)
    resp = await client.get(f"{API}/tasks/{task['id']}?user_id={bob_id}", headers=bob)
    assert resp.status_code == 404


PROTECTED = [
    ("POST", "/users/me/password"),
    ("POST", "/auth/logout"),
    ("GET", "/users/me"),
    ("PATCH", "/users/me"),
    ("DELETE", "/users/me"),
    ("GET", "/users/me/tasks"),
    ("GET", "/users/me/agents"),
    ("POST", "/agents"),
    ("GET", "/agents"),
    ("GET", "/agents/1"),
    ("PATCH", "/agents/1"),
    ("DELETE", "/agents/1"),
    ("GET", "/agents/1/status"),
    ("GET", "/agents/1/output"),
    ("GET", "/agents/1/tasks"),
    ("POST", "/tasks"),
    ("GET", "/tasks"),
    ("GET", "/tasks/1"),
    ("PATCH", "/tasks/1"),
    ("DELETE", "/tasks/1"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
async def test_every_protected_endpoint_requires_authentication(client: AsyncClient, method, path):
    resp = await client.request(
        method, f"{API}{path}", json={} if method in {"POST", "PATCH"} else None
    )
    assert resp.status_code == 401, (method, path)
    assert resp.json()["error"]["code"] == "not_authenticated"
    assert resp.headers["www-authenticate"] == "Bearer"
