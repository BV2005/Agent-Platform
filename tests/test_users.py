from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent
from app.models.task import Task
from tests.conftest import create_agent, create_task

ME = "/api/v1/users/me"


async def test_get_profile(client: AsyncClient, alice):
    resp = await client.get(ME, headers=alice)
    assert resp.status_code == 200
    assert resp.json()["email"] == "alice@example.com"


async def test_update_profile(client: AsyncClient, alice):
    resp = await client.patch(ME, json={"full_name": "  Alice A.  "}, headers=alice)
    assert resp.status_code == 200
    assert resp.json()["full_name"] == "Alice A."

    resp = await client.patch(ME, json={"email": "Alice.New@Example.com"}, headers=alice)
    assert resp.json()["email"] == "alice.new@example.com"
    assert (await client.get(ME, headers=alice)).json()["full_name"] == "Alice A."  # untouched


async def test_update_profile_conflict_and_validation(client: AsyncClient, alice, bob):
    taken = await client.patch(ME, json={"email": "bob@example.com"}, headers=alice)
    assert taken.status_code == 409
    for payload in [
        {"email": None},
        {"email": "bad"},
        {"password": "x"},
        {"id": 99},
        {"hashed_password": "x"},
    ]:
        resp = await client.patch(ME, json=payload, headers=alice)
        assert resp.status_code == 422, payload
    assert (await client.patch(ME, json={}, headers=alice)).status_code == 200  # no-op is fine


async def test_delete_account_cascades_and_kills_token(
    client: AsyncClient, alice, bob, db_session: AsyncSession
):
    agent = await create_agent(client, alice)
    await create_task(client, alice, agent_id=agent["id"])
    await create_task(client, alice)
    bobs_agent = await create_agent(client, bob, name="Bob's agent")

    assert (await client.delete(ME, headers=alice)).status_code == 204

    assert (await client.get(ME, headers=alice)).status_code == 401
    assert (await db_session.execute(select(func.count()).select_from(Task))).scalar_one() == 0
    remaining = (await db_session.execute(select(Agent.id))).scalars().all()
    assert remaining == [bobs_agent["id"]]  # bob untouched
    # email is free again
    resp = await client.post(
        "/api/v1/auth/register", json={"email": "alice@example.com", "password": "Sup3rSecret!"}
    )
    assert resp.status_code == 201


async def test_me_agents_and_tasks_are_scoped_and_paginated(client: AsyncClient, alice, bob):
    for i in range(3):
        await create_agent(client, alice, name=f"agent-{i}")
        await create_task(client, alice, name=f"task-{i}")
    await create_agent(client, bob, name="bobs")
    await create_task(client, bob, name="bobs-task")

    agents = (await client.get("/api/v1/users/me/agents", headers=alice)).json()
    assert agents["total"] == 3
    assert {a["name"] for a in agents["items"]} == {"agent-0", "agent-1", "agent-2"}

    page = (await client.get("/api/v1/users/me/tasks?limit=2&offset=2", headers=alice)).json()
    assert (page["total"], page["limit"], page["offset"], len(page["items"])) == (3, 2, 2, 1)
    assert all(t["name"].startswith("task-") for t in page["items"])

    bad = await client.get("/api/v1/users/me/tasks?limit=0", headers=alice)
    assert bad.status_code == 422
    assert (await client.get("/api/v1/users/me/tasks?limit=101", headers=alice)).status_code == 422
    assert (await client.get("/api/v1/users/me/tasks?offset=-1", headers=alice)).status_code == 422
