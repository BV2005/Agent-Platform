import asyncio

from httpx import AsyncClient

from tests.conftest import create_agent, create_task, set_task_status

TASKS = "/api/v1/tasks"


async def test_create_task_defaults(client: AsyncClient, alice):
    task = await create_task(client, alice, description="Quarterly numbers")
    assert task["status"] == "pending"
    assert task["agent_id"] is None
    assert task["description"] == "Quarterly numbers"
    assert task["created_at"] == task["updated_at"] or task["updated_at"] >= task["created_at"]


async def test_task_with_agent_association(client: AsyncClient, alice):
    agent = await create_agent(client, alice)
    task = await create_task(client, alice, agent_id=agent["id"])
    assert task["agent_id"] == agent["id"]
    fetched = await client.get(f"{TASKS}/{task['id']}", headers=alice)
    assert fetched.json()["agent_id"] == agent["id"]


async def test_task_validation(client: AsyncClient, alice):
    bad = [
        {"name": ""},
        {"name": "x" * 201},
        {"name": "ok", "status": "running-fast"},
        {"name": "ok", "agent_id": 0},
        {"name": "ok", "agent_id": "abc"},
        {"name": "ok", "user_id": 1},
        {},
    ]
    for payload in bad:
        assert (await client.post(TASKS, json=payload, headers=alice)).status_code == 422, payload


async def test_task_with_missing_agent_is_404(client: AsyncClient, alice):
    resp = await client.post(TASKS, json={"name": "t", "agent_id": 12345}, headers=alice)
    assert resp.status_code == 404
    assert resp.json()["error"]["message"] == "Agent not found."


async def test_list_tasks_filters_and_pagination(client: AsyncClient, alice, session_factory):
    agent = await create_agent(client, alice)
    await create_task(client, alice, name="a")
    b = await create_task(client, alice, name="b", agent_id=agent["id"])
    c = await create_task(client, alice, name="c", agent_id=agent["id"])
    await set_task_status(session_factory, b["id"], "in_progress")
    await set_task_status(session_factory, c["id"], "completed")

    everything = (await client.get(TASKS, headers=alice)).json()
    assert everything["total"] == 3
    assert [t["name"] for t in everything["items"]] == ["c", "b", "a"]

    by_status = (await client.get(f"{TASKS}?status=in_progress", headers=alice)).json()
    assert [t["name"] for t in by_status["items"]] == ["b"]
    by_agent = (await client.get(f"{TASKS}?agent_id={agent['id']}", headers=alice)).json()
    assert by_agent["total"] == 2
    combined = (
        await client.get(f"{TASKS}?agent_id={agent['id']}&status=completed", headers=alice)
    ).json()
    assert [t["name"] for t in combined["items"]] == ["c"]
    paged = (await client.get(f"{TASKS}?limit=1&offset=1", headers=alice)).json()
    assert [t["name"] for t in paged["items"]] == ["b"] and paged["total"] == 3


async def test_update_task_and_timestamps(client: AsyncClient, alice):
    task = await create_task(client, alice)
    await asyncio.sleep(0.01)
    resp = await client.patch(
        f"{TASKS}/{task['id']}", json={"description": "now", "name": " Done "}, headers=alice
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "pending" and body["name"] == "Done"
    assert body["created_at"] == task["created_at"]
    assert body["updated_at"] > task["updated_at"]


async def test_assign_and_unassign_agent(client: AsyncClient, alice):
    agent = await create_agent(client, alice)
    task = await create_task(client, alice)
    url = f"{TASKS}/{task['id']}"

    assigned = await client.patch(url, json={"agent_id": agent["id"]}, headers=alice)
    assert assigned.json()["agent_id"] == agent["id"]
    untouched = await client.patch(url, json={"name": "renamed"}, headers=alice)
    assert untouched.json()["agent_id"] == agent["id"]  # omitted != null
    detached = await client.patch(url, json={"agent_id": None}, headers=alice)
    assert detached.json()["agent_id"] is None
    missing = await client.patch(url, json={"agent_id": 9999}, headers=alice)
    assert missing.status_code == 404


async def test_update_rejects_nulls_and_bad_values(client: AsyncClient, alice):
    task = await create_task(client, alice)
    url = f"{TASKS}/{task['id']}"
    for payload in [
        {"name": None},
        {"status": None},
        {"status": "nope"},
        {"user_id": 2},
        {"id": 5},
    ]:
        assert (await client.patch(url, json=payload, headers=alice)).status_code == 422, payload
    assert (await client.patch(url, json={"description": None}, headers=alice)).status_code == 200


async def test_delete_task(client: AsyncClient, alice):
    task = await create_task(client, alice)
    assert (await client.delete(f"{TASKS}/{task['id']}", headers=alice)).status_code == 204
    assert (await client.get(f"{TASKS}/{task['id']}", headers=alice)).status_code == 404
    assert (await client.delete(f"{TASKS}/{task['id']}", headers=alice)).status_code == 404
