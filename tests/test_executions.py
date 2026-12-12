"""Execution endpoints against PostgreSQL, through the real app and auth."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.db import session as session_module
from app.engine.exceptions import RateLimitError
from app.engine.executionengine import ExecutionEngine
from app.main import create_app
from app.models.agent import Agent
from app.models.enums import ExecutionStatus
from app.repositories.agent import AgentRepository
from app.repositories.execution import ExecutionRepository
from app.repositories.modelcatalog import ModelCatalogRepository
from app.schemas.execution import Conversation, ExecutionError
from app.schemas.providers import ModelInfo, ModelResponse
from app.services.execution import ExecutionService, ModelCatalogCache
from app.services.task import TaskService
from tests.conftest import PASSWORD, create_agent, create_task, seed_catalog_for


@pytest_asyncio.fixture
async def client(
    session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    """conftest's client, plus the queues the lifespan would create (ASGITransport skips it)."""
    monkeypatch.setattr(session_module, "get_session_factory", lambda: session_factory)
    app = create_app()
    app.state.ready_queue = asyncio.Queue()
    app.state.outcome_queue = asyncio.Queue()
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        http.app = app  # type: ignore[attr-defined] - lets tests inspect the queues
        yield http


async def _task_with_agent(client: AsyncClient, headers) -> dict:
    agent = await create_agent(client, headers)
    return await create_task(client, headers, agent_id=agent["id"])


async def test_create_list_and_get_an_execution(client: AsyncClient, alice):
    task = await _task_with_agent(client, alice)

    created = await client.post(
        f"/api/v1/tasks/{task['id']}/executions",
        json={"input_prompt": "Summarize Q3."},
        headers=alice,
    )
    assert created.status_code == 201, created.text
    execution = created.json()
    assert execution["status"] == "created"
    assert execution["input_prompt"] == "Summarize Q3."
    assert execution["agent_config"]["model"] == "claude-sonnet-4-6"
    assert client.app.state.ready_queue.get_nowait() == execution["execution_id"]

    fetched = await client.get(f"/api/v1/executions/{execution['execution_id']}", headers=alice)
    assert fetched.status_code == 200 and fetched.json() == execution

    listed = await client.get(f"/api/v1/tasks/{task['id']}/executions", headers=alice)
    assert [e["execution_id"] for e in listed.json()["items"]] == [execution["execution_id"]]

    task_now = await client.get(f"/api/v1/tasks/{task['id']}", headers=alice)
    assert task_now.json()["status"] == "pending"


async def test_second_execution_is_409_while_the_first_is_queued(client: AsyncClient, alice):
    task = await _task_with_agent(client, alice)
    url = f"/api/v1/tasks/{task['id']}/executions"

    assert (await client.post(url, json={"input_prompt": "a"}, headers=alice)).status_code == 201
    second = await client.post(url, json={"input_prompt": "b"}, headers=alice)
    assert second.status_code == 409


async def test_a_run_finishing_during_the_request_does_not_cause_a_needless_409(
    client: AsyncClient, alice, session_factory: async_sessionmaker[AsyncSession]
):
    """The worker has written the first run's result but not committed it yet.

    The request must not be refused because it looked a moment too early: the INSERT waits
    for the worker's commit, and then succeeds.
    """
    task = await _task_with_agent(client, alice)
    url = f"/api/v1/tasks/{task['id']}/executions"
    first = (await client.post(url, json={"input_prompt": "a"}, headers=alice)).json()

    async with session_factory() as worker:  # what the outcome worker does, minus the commit
        await ExecutionRepository(worker).save_result(first["execution_id"], "done")
        second = asyncio.create_task(client.post(url, json={"input_prompt": "b"}, headers=alice))
        await asyncio.sleep(0.3)
        assert not second.done()  # waiting for the worker's commit, not refused
        await worker.commit()

    resp = await asyncio.wait_for(second, timeout=5)
    assert resp.status_code == 201, resp.text


async def test_a_run_started_while_the_previous_result_is_saved_sets_the_task_pending(
    client: AsyncClient, alice, session_factory: async_sessionmaker[AsyncSession]
):
    """The request reads the task (in progress), then waits for the previous run's commit.

    After waiting, the task must move from that run's real result (completed) to pending,
    not be judged from the copy read before the wait.
    """
    task = await _task_with_agent(client, alice)
    url = f"/api/v1/tasks/{task['id']}/executions"
    first = (await client.post(url, json={"input_prompt": "a"}, headers=alice)).json()
    async with session_factory() as worker:  # a worker picks the first run up
        await ExecutionRepository(worker).claim(first["execution_id"])
        await TaskService(worker).record_execution_status(task["id"], ExecutionStatus.RUNNING)
        await worker.commit()

    async with session_factory() as worker:  # ...and saves its result, not committed yet
        await ExecutionRepository(worker).save_result(first["execution_id"], "done")
        await TaskService(worker).record_execution_status(task["id"], ExecutionStatus.COMPLETED)
        second = asyncio.create_task(client.post(url, json={"input_prompt": "b"}, headers=alice))
        try:
            await asyncio.sleep(0.3)
            assert not second.done()  # waiting for the worker's commit
        finally:
            await worker.commit()

    resp = await asyncio.wait_for(second, timeout=5)
    assert resp.status_code == 201, resp.text
    status = (await client.get(f"/api/v1/tasks/{task['id']}", headers=alice)).json()["status"]
    assert status == "pending"  # not stuck on "completed"


async def test_an_empty_error_and_context_are_sql_null_not_json_null(
    client: AsyncClient, alice, session_factory: async_sessionmaker[AsyncSession]
):
    """So that plain SQL such as ``WHERE error IS NULL`` finds runs without an error."""
    task = await _task_with_agent(client, alice)
    url = f"/api/v1/tasks/{task['id']}/executions"
    execution_id = (await client.post(url, json={"input_prompt": "a"}, headers=alice)).json()[
        "execution_id"
    ]
    query = text(
        "SELECT error IS NULL, execution_context IS NULL FROM executions WHERE execution_id = :i"
    )
    async with session_factory() as session:
        assert (await session.execute(query, {"i": execution_id})).one() == (True, True)
        await ExecutionRepository(session).save_result(execution_id, "done")
        await session.commit()
        assert (await session.execute(query, {"i": execution_id})).one() == (True, True)


async def test_startup_cancels_runs_a_stopped_process_left_queued_or_running(
    client: AsyncClient, alice, session_factory: async_sessionmaker[AsyncSession]
):
    queued, running = await _task_with_agent(client, alice), await _task_with_agent(client, alice)
    runs = {}
    for task in (queued, running):
        url = f"/api/v1/tasks/{task['id']}/executions"
        created = await client.post(url, json={"input_prompt": "a"}, headers=alice)
        runs[task["id"]] = created.json()
    async with session_factory() as worker:  # a worker had picked one up when the process died
        await ExecutionRepository(worker).claim(runs[running["id"]]["execution_id"])
        await TaskService(worker).record_execution_status(running["id"], ExecutionStatus.RUNNING)
        await worker.commit()

    async with session_factory() as session:  # the next startup
        recovered = await ExecutionService(
            session, asyncio.Queue(), asyncio.Queue()
        ).recover_interrupted()

    assert recovered == 2
    for task in (queued, running):
        run_id = runs[task["id"]]["execution_id"]
        run = (await client.get(f"/api/v1/executions/{run_id}", headers=alice)).json()
        assert (run["status"], run["error"]["code"]) == ("cancelled", "interrupted")
        now = (await client.get(f"/api/v1/tasks/{task['id']}", headers=alice)).json()
        assert now["status"] == "cancelled"
    # No longer blocked: the task can run again, the agent can be deleted.
    again = await client.post(
        f"/api/v1/tasks/{queued['id']}/executions", json={"input_prompt": "b"}, headers=alice
    )
    assert again.status_code == 201
    deleted = await client.delete(f"/api/v1/agents/{running['agent_id']}", headers=alice)
    assert deleted.status_code == 204


async def test_each_run_refreshes_its_model_in_the_engines_catalog(
    client: AsyncClient, alice, session_factory: async_sessionmaker[AsyncSession]
):
    """The engine's catalog was loaded at startup; the database has changed since."""
    task = await _task_with_agent(client, alice)  # anthropic / claude-sonnet-4-6
    url = f"/api/v1/tasks/{task['id']}/executions"
    execution_id = (await client.post(url, json={"input_prompt": "a"}, headers=alice)).json()[
        "execution_id"
    ]
    async with session_factory() as session:
        owner = (await session.execute(text("SELECT id FROM users"))).scalar_one()
    key = (owner, "anthropic", "claude-sonnet-4-6", "api")
    outdated = ModelInfo(provider_name="anthropic", model_name="claude-sonnet-4-6")
    catalog = {key: outdated}
    seen = {}

    class Engine:
        async def execute(self, *, context, agent, execution_input):
            seen.update(catalog)  # what the engine sees for this run
            response = ModelResponse(
                model_name=agent.model, task_output="ok", stop_reason="end_turn"
            )
            return response, context

    outcomes: asyncio.Queue = asyncio.Queue()
    async with session_factory() as session:
        current = await ModelCatalogRepository(session).get_model(*key)
        service = ExecutionService(
            session, asyncio.Queue(), outcomes, model_catalog=ModelCatalogCache(catalog)
        )
        await service.run_execution(execution_id, Engine())

    assert current != outdated
    assert seen[key] == current
    assert outcomes.get_nowait().error is None


async def test_a_run_saved_despite_a_commit_error_is_still_queued(
    client: AsyncClient, alice, monkeypatch: pytest.MonkeyPatch
):
    """The COMMIT reached PostgreSQL, but the connection dropped before its acknowledgement."""
    task = await _task_with_agent(client, alice)
    real_commit, lost = AsyncSession.commit, []

    async def commit_then_lose_the_acknowledgement(self):
        await real_commit(self)
        if not lost:
            lost.append(True)
            raise OperationalError("COMMIT", {}, ConnectionResetError("connection lost"))

    monkeypatch.setattr(AsyncSession, "commit", commit_then_lose_the_acknowledgement)
    resp = await client.post(
        f"/api/v1/tasks/{task['id']}/executions", json={"input_prompt": "a"}, headers=alice
    )
    monkeypatch.setattr(AsyncSession, "commit", real_commit)

    assert lost  # the simulated failure happened
    assert resp.status_code == 201, resp.text
    assert client.app.state.ready_queue.get_nowait() == resp.json()["execution_id"]
    now = (await client.get(f"/api/v1/tasks/{task['id']}", headers=alice)).json()
    assert now["status"] == "pending"


async def test_a_run_not_saved_by_a_failed_commit_is_not_queued(
    client: AsyncClient, alice, monkeypatch: pytest.MonkeyPatch
):
    task = await _task_with_agent(client, alice)
    real_commit, failed = AsyncSession.commit, []

    async def commit_fails(self):
        if not failed:
            failed.append(True)
            raise OperationalError("COMMIT", {}, ConnectionResetError("connection lost"))
        await real_commit(self)

    monkeypatch.setattr(AsyncSession, "commit", commit_fails)
    resp = await client.post(
        f"/api/v1/tasks/{task['id']}/executions", json={"input_prompt": "a"}, headers=alice
    )
    monkeypatch.setattr(AsyncSession, "commit", real_commit)

    assert failed
    assert resp.status_code == 500
    assert client.app.state.ready_queue.empty()
    listed = await client.get(f"/api/v1/tasks/{task['id']}/executions", headers=alice)
    assert listed.json()["items"] == []


async def _finished_execution(client, headers, task, session_factory) -> int:
    url = f"/api/v1/tasks/{task['id']}/executions"
    execution = (await client.post(url, json={"input_prompt": "a"}, headers=headers)).json()
    async with session_factory() as session:
        await ExecutionRepository(session).save_result(execution["execution_id"], "done")
        await session.commit()
    return execution["execution_id"]


async def test_deleting_an_agent_deletes_its_executions_and_keeps_its_tasks(
    client: AsyncClient, alice, session_factory: async_sessionmaker[AsyncSession]
):
    doomed_task = await _task_with_agent(client, alice)
    kept_task = await _task_with_agent(client, alice)
    doomed = await _finished_execution(client, alice, doomed_task, session_factory)
    kept = await _finished_execution(client, alice, kept_task, session_factory)

    resp = await client.delete(f"/api/v1/agents/{doomed_task['agent_id']}", headers=alice)

    assert resp.status_code == 204
    assert (await client.get(f"/api/v1/executions/{doomed}", headers=alice)).status_code == 404
    task = (await client.get(f"/api/v1/tasks/{doomed_task['id']}", headers=alice)).json()
    assert task["agent_id"] is None  # the task itself is kept
    # Another agent's executions are untouched.
    assert (await client.get(f"/api/v1/executions/{kept}", headers=alice)).status_code == 200


async def test_an_agent_with_a_queued_execution_cannot_be_deleted(client: AsyncClient, alice):
    task = await _task_with_agent(client, alice)
    url = f"/api/v1/tasks/{task['id']}/executions"
    execution = (await client.post(url, json={"input_prompt": "a"}, headers=alice)).json()

    resp = await client.delete(f"/api/v1/agents/{task['agent_id']}", headers=alice)

    assert resp.status_code == 409
    assert resp.json()["error"]["message"] == "This agent has an execution queued or running."
    agent = await client.get(f"/api/v1/agents/{task['agent_id']}", headers=alice)
    assert agent.status_code == 200  # not deleted
    fetched = await client.get(f"/api/v1/executions/{execution['execution_id']}", headers=alice)
    assert fetched.status_code == 200


async def test_an_agent_deleted_while_its_execution_is_created_gives_404_and_no_row(
    client: AsyncClient,
    alice,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
):
    task = await _task_with_agent(client, alice)
    read_agent = AgentRepository.get

    async def read_then_concurrent_delete(self, agent_id):
        agent = await read_agent(self, agent_id)
        async with session_factory() as other:  # another request deletes the agent meanwhile
            await other.execute(delete(Agent).where(Agent.id == agent_id))
            await other.commit()
        return agent

    monkeypatch.setattr(AgentRepository, "get", read_then_concurrent_delete)
    resp = await client.post(
        f"/api/v1/tasks/{task['id']}/executions", json={"input_prompt": "a"}, headers=alice
    )
    monkeypatch.setattr(AgentRepository, "get", read_agent)

    assert resp.status_code == 404, resp.text
    assert resp.json()["error"]["message"] == "Agent not found."
    listed = await client.get(f"/api/v1/tasks/{task['id']}/executions", headers=alice)
    assert listed.json()["items"] == []  # nothing was written
    assert client.app.state.ready_queue.empty()


async def _delete_while_a_run_is_being_created(
    client: AsyncClient, alice, session_factory, task: dict, url: str
):
    """DELETE ``url`` while another transaction has inserted a run for ``task``, uncommitted."""
    async with session_factory() as creating:
        agent = await AgentRepository(creating).get(task["agent_id"])
        await ExecutionRepository(creating).create_for_agent(task["id"], agent, input_prompt="a")
        await creating.flush()
        deleting = asyncio.create_task(client.delete(url, headers=alice))
        try:
            await asyncio.sleep(0.3)
            assert not deleting.done()  # waits for the run's creation to commit
        finally:
            await creating.commit()
    return await asyncio.wait_for(deleting, timeout=5)


async def test_an_agent_delete_racing_a_new_run_is_refused_and_keeps_the_run(
    client: AsyncClient, alice, session_factory: async_sessionmaker[AsyncSession]
):
    task = await _task_with_agent(client, alice)

    resp = await _delete_while_a_run_is_being_created(
        client, alice, session_factory, task, f"/api/v1/agents/{task['agent_id']}"
    )

    assert resp.status_code == 409, resp.text  # not 204 with the new run cascaded away
    runs = await client.get(f"/api/v1/tasks/{task['id']}/executions", headers=alice)
    assert len(runs.json()["items"]) == 1


async def test_a_task_delete_racing_a_new_run_is_refused_and_keeps_the_run(
    client: AsyncClient, alice, session_factory: async_sessionmaker[AsyncSession]
):
    task = await _task_with_agent(client, alice)

    resp = await _delete_while_a_run_is_being_created(
        client, alice, session_factory, task, f"/api/v1/tasks/{task['id']}"
    )

    assert resp.status_code == 409, resp.text
    runs = await client.get(f"/api/v1/tasks/{task['id']}/executions", headers=alice)
    assert len(runs.json()["items"]) == 1


async def test_an_agent_being_edited_does_not_hold_up_new_runs(
    client: AsyncClient, alice, monkeypatch: pytest.MonkeyPatch
):
    """An agent update row-locks the agent (FOR NO KEY UPDATE); creating a run must not wait."""
    task = await _task_with_agent(client, alice)
    editing, release = asyncio.Event(), asyncio.Event()
    get_model = ModelCatalogRepository.get_model

    async def edit_pauses(self, *args, **kwargs):
        editing.set()
        await release.wait()  # the update is in progress, holding the agent's row lock
        return await get_model(self, *args, **kwargs)

    monkeypatch.setattr(ModelCatalogRepository, "get_model", edit_pauses)
    update = asyncio.create_task(
        client.patch(f"/api/v1/agents/{task['agent_id']}", json={"name": "x"}, headers=alice)
    )
    await asyncio.wait_for(editing.wait(), timeout=5)
    try:
        run = await asyncio.wait_for(
            client.post(
                f"/api/v1/tasks/{task['id']}/executions", json={"input_prompt": "a"}, headers=alice
            ),
            timeout=3,
        )
        assert run.status_code == 201, run.text
    finally:
        release.set()
        await asyncio.wait_for(update, timeout=5)


async def test_task_without_an_agent_cannot_be_executed(client: AsyncClient, alice):
    task = await create_task(client, alice)
    resp = await client.post(
        f"/api/v1/tasks/{task['id']}/executions", json={"input_prompt": "a"}, headers=alice
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["message"] == "This task has no agent assigned."


async def test_users_cannot_touch_each_others_executions(client: AsyncClient, alice, bob):
    task = await _task_with_agent(client, alice)
    created = await client.post(
        f"/api/v1/tasks/{task['id']}/executions", json={"input_prompt": "a"}, headers=alice
    )
    execution_id = created.json()["execution_id"]

    assert (await client.get(f"/api/v1/executions/{execution_id}", headers=bob)).status_code == 404
    assert (
        await client.get(f"/api/v1/tasks/{task['id']}/executions", headers=bob)
    ).status_code == 404
    assert (
        await client.post(
            f"/api/v1/tasks/{task['id']}/executions", json={"input_prompt": "x"}, headers=bob
        )
    ).status_code == 404


async def test_unknown_execution_is_404(client: AsyncClient, alice):
    assert (await client.get("/api/v1/executions/999", headers=alice)).status_code == 404


async def test_a_task_with_an_active_execution_cannot_be_deleted(client: AsyncClient, alice):
    task = await _task_with_agent(client, alice)
    await client.post(
        f"/api/v1/tasks/{task['id']}/executions", json={"input_prompt": "a"}, headers=alice
    )

    resp = await client.delete(f"/api/v1/tasks/{task['id']}", headers=alice)

    assert resp.status_code == 409
    assert (await client.get(f"/api/v1/tasks/{task['id']}", headers=alice)).status_code == 200


async def test_clients_cannot_set_task_status(client: AsyncClient, alice):
    created = await client.post(
        "/api/v1/tasks", json={"name": "t", "status": "completed"}, headers=alice
    )
    assert created.status_code == 422
    task = await create_task(client, alice)
    patched = await client.patch(
        f"/api/v1/tasks/{task['id']}", json={"status": "completed"}, headers=alice
    )
    assert patched.status_code == 422
    assert (await client.get(f"/api/v1/tasks/{task['id']}", headers=alice)).json()[
        "status"
    ] == "pending"


async def test_simultaneous_posts_create_exactly_one_execution(client: AsyncClient, alice):
    task = await _task_with_agent(client, alice)
    url = f"/api/v1/tasks/{task['id']}/executions"

    responses = await asyncio.gather(
        *(client.post(url, json={"input_prompt": str(i)}, headers=alice) for i in range(5))
    )

    assert sorted(r.status_code for r in responses) == [201, 409, 409, 409, 409]
    listed = await client.get(url, headers=alice)
    assert len(listed.json()["items"]) == 1


# ------------------------------------------------------------- per-user limit on active runs
@pytest.fixture
def limit_two(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "max_active_executions_per_user", 2)


async def _run(client: AsyncClient, headers, task: dict, prompt: str = "go"):
    return await client.post(
        f"/api/v1/tasks/{task['id']}/executions", json={"input_prompt": prompt}, headers=headers
    )


async def test_a_user_at_the_active_run_limit_gets_429(client: AsyncClient, alice, bob, limit_two):
    tasks = [await _task_with_agent(client, alice) for _ in range(3)]
    assert (await _run(client, alice, tasks[0])).status_code == 201
    assert (await _run(client, alice, tasks[1])).status_code == 201

    refused = await _run(client, alice, tasks[2])

    assert refused.status_code == 429, refused.text
    assert refused.json()["error"]["code"] == "too_many_requests"
    assert "limit is 2" in refused.json()["error"]["message"]
    # Nothing was written for the refused run, and the queue holds only the two accepted ones.
    assert (await client.get(f"/api/v1/tasks/{tasks[2]['id']}/executions", headers=alice)).json()[
        "total"
    ] == 0
    assert client.app.state.ready_queue.qsize() == 2
    # The limit is per user: another user is not affected.
    assert (await _run(client, bob, await _task_with_agent(client, bob))).status_code == 201


async def test_a_finished_run_frees_a_slot(
    client: AsyncClient, alice, limit_two, session_factory
):
    tasks = [await _task_with_agent(client, alice) for _ in range(3)]
    first = (await _run(client, alice, tasks[0])).json()["execution_id"]
    assert (await _run(client, alice, tasks[1])).status_code == 201
    async with session_factory() as session:
        await ExecutionRepository(session).save_result(first, "done", None)
        await session.commit()

    assert (await _run(client, alice, tasks[2])).status_code == 201


async def test_simultaneous_runs_on_different_tasks_cannot_exceed_the_limit(
    client: AsyncClient, alice, limit_two
):
    tasks = [await _task_with_agent(client, alice) for _ in range(5)]

    responses = await asyncio.gather(*(_run(client, alice, task) for task in tasks))

    # Without the lock on the user row, all five could count 0 active runs and pass.
    assert sorted(r.status_code for r in responses) == [201, 201, 429, 429, 429]
    listed = await client.get("/api/v1/executions", headers=alice)
    assert listed.json()["total"] == 2


# ------------------------------------------------------------------- execution lists (paged)
async def test_the_cross_task_list_is_paged_newest_first_and_only_the_callers(
    client: AsyncClient, alice, bob, session_factory
):
    first, second = [await _task_with_agent(client, alice) for _ in range(2)]
    ids = [
        (await _run(client, alice, task, prompt="x" * 500)).json()["execution_id"]
        for task in (first, second)
    ]
    async with session_factory() as session:
        await ExecutionRepository(session).save_failure(
            ids[0], ExecutionError(code="boom", message="Boom."), None
        )
        await session.commit()
    await _run(client, bob, await _task_with_agent(client, bob))

    page = (await client.get("/api/v1/executions?limit=1", headers=alice)).json()

    assert page["total"] == 2 and page["limit"] == 1
    newest = page["items"][0]
    assert newest["execution_id"] == ids[1]
    assert newest["task_name"] == second["name"] and newest["model"] == "claude-sonnet-4-6"
    assert newest["agent_name"] == "Researcher"
    assert newest["input_preview"] == "x" * 200  # cut in SQL; the full prompt is not sent
    assert not {"input_prompt", "final_output", "execution_context", "agent_config"} & set(newest)
    assert page["status_counts"] == {
        "created": 1, "running": 0, "completed": 0, "failed": 1, "cancelled": 0
    }

    older = (await client.get("/api/v1/executions?limit=1&offset=1", headers=alice)).json()
    assert [e["execution_id"] for e in older["items"]] == [ids[0]]
    assert older["items"][0]["error"]["code"] == "boom"

    failed = (
        await client.get("/api/v1/executions?status=failed&status=cancelled", headers=alice)
    ).json()
    assert [e["execution_id"] for e in failed["items"]] == [ids[0]] and failed["total"] == 1
    # Counts ignore the status filter, so every filter button can show its number.
    assert failed["status_counts"]["created"] == 1


async def test_a_tasks_list_is_paged_and_counts_only_that_task(
    client: AsyncClient, alice, session_factory
):
    task, other = [await _task_with_agent(client, alice) for _ in range(2)]
    ids = []
    for _ in range(3):
        execution_id = (await _run(client, alice, task)).json()["execution_id"]
        ids.append(execution_id)
        async with session_factory() as session:
            await ExecutionRepository(session).save_result(execution_id, "ok", None)
            await session.commit()
    await _run(client, alice, other)

    page = (
        await client.get(f"/api/v1/tasks/{task['id']}/executions?limit=2", headers=alice)
    ).json()

    assert [e["execution_id"] for e in page["items"]] == ids[:0:-1]  # newest two
    assert page["total"] == 3 and page["status_counts"]["completed"] == 3
    assert page["status_counts"]["created"] == 0  # the other task's run is not counted


# ------------------------------------------------------------------------ end to end
@pytest_asyncio.fixture
async def live_client(
    session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    """The real app *with its lifespan*: engine, queues and background workers all running."""
    from app import main

    monkeypatch.setattr(session_module, "get_session_factory", lambda: session_factory)
    monkeypatch.setattr(main, "get_session_factory", lambda: session_factory)
    monkeypatch.setattr(main, "dispose_engine", AsyncMock())  # the test engine is conftest's
    app = create_app()
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as http:
            yield http


def _stub_engine(monkeypatch, *, raises: Exception | None = None) -> None:
    """Replace only the provider call; queues, workers, sessions and persistence are real."""

    async def execute(self, *, context, agent, execution_input):
        if raises is not None:
            raise raises
        output = f"{agent.model} says: {execution_input.upper()}"
        context.conversation_history.append(
            Conversation(input_prompt=execution_input, output_prompt=output)
        )
        response = ModelResponse(
            model_name=agent.model,
            task_output=output,
            input_tokens=12,
            output_tokens=9,
            stop_reason="end_turn",
            provider_request_id="req_e2e",
        )
        return response, context

    monkeypatch.setattr(ExecutionEngine, "execute", execute)


async def _wait_until_finished(client: AsyncClient, execution_id: int, headers) -> dict:
    for _ in range(100):
        body = (await client.get(f"/api/v1/executions/{execution_id}", headers=headers)).json()
        if body["status"] in ("completed", "failed"):
            return body
        await asyncio.sleep(0.05)
    raise AssertionError(f"execution {execution_id} did not finish: {body}")


async def test_end_to_end_submit_run_and_read_the_persisted_result(
    live_client: AsyncClient, monkeypatch, session_factory
):
    _stub_engine(monkeypatch)
    resp = await live_client.post(
        "/api/v1/auth/register", json={"email": "e2e@example.com", "password": PASSWORD}
    )
    assert resp.status_code == 201
    # Added after startup: the run must pick it up from the database.
    await seed_catalog_for(session_factory, resp.json()["id"])
    token = (
        await live_client.post(
            "/api/v1/auth/login", json={"email": "e2e@example.com", "password": PASSWORD}
        )
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    task = await _task_with_agent(live_client, headers)

    created = await live_client.post(
        f"/api/v1/tasks/{task['id']}/executions",
        json={"input_prompt": "summarize q3"},
        headers=headers,
    )
    assert created.status_code == 201, created.text

    done = await _wait_until_finished(live_client, created.json()["execution_id"], headers)

    assert done["status"] == "completed"
    assert done["final_output"] == "claude-sonnet-4-6 says: SUMMARIZE Q3"
    assert done["error"] is None
    assert (done["input_tokens"], done["output_tokens"]) == (12, 9)
    assert done["stop_reason"] == "end_turn" and done["provider_request_id"] == "req_e2e"
    assert done["execution_context"]["conversation_history"][0]["input_prompt"] == "summarize q3"
    assert done["started_at"] and done["completed_at"]
    task_now = await live_client.get(f"/api/v1/tasks/{task['id']}", headers=headers)
    assert task_now.json()["status"] == "completed"

    # Finished, so the task can run again.
    again = await live_client.post(
        f"/api/v1/tasks/{task['id']}/executions", json={"input_prompt": "again"}, headers=headers
    )
    assert again.status_code == 201


async def test_end_to_end_a_failed_run_is_persisted_with_its_error(
    live_client: AsyncClient, monkeypatch, session_factory
):
    _stub_engine(monkeypatch, raises=RateLimitError("anthropic", retry_after=3.0))
    registered = await live_client.post(
        "/api/v1/auth/register", json={"email": "e2e-fail@example.com", "password": PASSWORD}
    )
    await seed_catalog_for(session_factory, registered.json()["id"])
    token = (
        await live_client.post(
            "/api/v1/auth/login", json={"email": "e2e-fail@example.com", "password": PASSWORD}
        )
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    task = await _task_with_agent(live_client, headers)

    created = await live_client.post(
        f"/api/v1/tasks/{task['id']}/executions", json={"input_prompt": "x"}, headers=headers
    )
    done = await _wait_until_finished(live_client, created.json()["execution_id"], headers)

    assert done["status"] == "failed" and done["final_output"] is None
    assert done["error"]["code"] == "provider_rate_limited"
    assert done["error"]["details"]["retry_after"] == 3.0
    task_now = await live_client.get(f"/api/v1/tasks/{task['id']}", headers=headers)
    assert task_now.json()["status"] == "failed"
