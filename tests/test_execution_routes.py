"""Execution routes and ownership rules, without a database.

Routes run with the current user and the service replaced via dependency overrides; the
service's ownership methods run on mocked repositories.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

import app.models  # noqa: F401 - configures the mappers Execution needs
from app.api.deps import get_current_user, get_execution_service
from app.core.exceptions import ConflictError, NotFoundError
from app.main import create_app
from app.models.enums import ExecutionStatus
from app.models.execution import Execution
from app.models.task import Task
from app.schemas.common import PaginationParams
from app.schemas.execution import ExecutionPage, ExecutionSummary
from app.services.execution import ExecutionService

NOW = datetime(2026, 12, 9, tzinfo=UTC)
ALICE = MagicMock(id=1)
AGENT_CONFIG = {"name": "a", "provider": "openai", "model": "gpt-4o", "config": {}}


def _execution(execution_id: int = 7, task_id: int = 3) -> Execution:
    return Execution(
        execution_id=execution_id,
        task_id=task_id,
        agent_id=2,
        agent_config=AGENT_CONFIG,
        input_prompt="hello",
        status=ExecutionStatus.CREATED,
        created_at=NOW,
        updated_at=NOW,
    )


@pytest.fixture
def service() -> MagicMock:
    return MagicMock(spec=ExecutionService)


@pytest.fixture
async def client(service):
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: ALICE
    app.dependency_overrides[get_execution_service] = lambda: service
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


# ------------------------------------------------------------------------------ routes
@pytest.mark.asyncio
async def test_post_creates_an_execution_for_the_caller(client, service):
    service.create_execution = AsyncMock(return_value=_execution())

    resp = await client.post("/api/v1/tasks/3/executions", json={"input_prompt": "  hello  "})

    assert resp.status_code == 201, resp.text
    service.create_execution.assert_awaited_once_with(
        user=ALICE,
        task_id=3,
        execution_input="hello",  # whitespace stripped
    )
    body = resp.json()
    assert body["execution_id"] == 7 and body["status"] == "created"
    assert body["agent_config"]["model"] == "gpt-4o"
    assert body["final_output"] is None and body["error"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"input_prompt": ""},
        {"input_prompt": "   "},
        {"input_prompt": "hi", "status": "x"},
        {"input_prompt": "hi\u0000there"},  # PostgreSQL cannot store NUL: a 422, not a 500
    ],
)
async def test_post_rejects_invalid_bodies(client, service, payload):
    service.create_execution = AsyncMock()

    resp = await client.post("/api/v1/tasks/3/executions", json=payload)

    assert resp.status_code == 422
    service.create_execution.assert_not_awaited()


@pytest.mark.asyncio
async def test_post_returns_409_while_the_task_has_an_active_execution(client, service):
    service.create_execution = AsyncMock(side_effect=ConflictError("busy"))

    resp = await client.post("/api/v1/tasks/3/executions", json={"input_prompt": "hi"})

    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"


def _page(*ids: int) -> ExecutionPage:
    now = datetime.now(UTC)
    items = [
        ExecutionSummary(
            execution_id=i,
            task_id=3,
            task_name="t",
            agent_id=9,
            agent_name="a",
            model="gpt-4o",
            status=ExecutionStatus.COMPLETED,
            input_preview="hi",
            error=None,
            started_at=now,
            completed_at=now,
            created_at=now,
            updated_at=now,
        )
        for i in ids
    ]
    counts = {status: 0 for status in ExecutionStatus}
    counts[ExecutionStatus.COMPLETED] = len(ids)
    return ExecutionPage(items=items, total=len(ids), limit=20, offset=0, status_counts=counts)


@pytest.mark.asyncio
async def test_list_returns_a_page_of_the_task_executions(client, service):
    service.list_executions = AsyncMock(return_value=_page(2, 1))

    resp = await client.get("/api/v1/tasks/3/executions?limit=5&offset=10")

    assert resp.status_code == 200
    body = resp.json()
    assert [e["execution_id"] for e in body["items"]] == [2, 1]
    assert "input_prompt" not in body["items"][0] and "final_output" not in body["items"][0]
    assert body["status_counts"]["completed"] == 2
    service.list_executions.assert_awaited_once_with(ALICE, 3, PaginationParams(5, 10))


@pytest.mark.asyncio
async def test_list_all_passes_page_and_repeated_status_filters(client, service):
    service.list_all_executions = AsyncMock(return_value=_page(4))

    resp = await client.get("/api/v1/executions?status=created&status=running&limit=3")

    assert resp.status_code == 200 and resp.json()["total"] == 1
    service.list_all_executions.assert_awaited_once_with(
        ALICE, PaginationParams(3, 0), [ExecutionStatus.CREATED, ExecutionStatus.RUNNING]
    )


@pytest.mark.asyncio
async def test_list_pages_are_bounded(client, service):
    service.list_all_executions = AsyncMock(return_value=_page())

    assert (await client.get("/api/v1/executions?limit=101")).status_code == 422
    assert (await client.get("/api/v1/executions?status=bogus")).status_code == 422
    assert (await client.get("/api/v1/tasks/3/executions?limit=0")).status_code == 422


@pytest.mark.asyncio
async def test_get_returns_one_execution(client, service):
    service.get_owned_execution = AsyncMock(return_value=_execution(7))

    resp = await client.get("/api/v1/executions/7")

    assert resp.status_code == 200 and resp.json()["execution_id"] == 7
    service.get_owned_execution.assert_awaited_once_with(ALICE, 7)


@pytest.mark.asyncio
async def test_not_owned_is_404(client, service):
    service.get_owned_execution = AsyncMock(side_effect=NotFoundError("Execution not found."))
    service.list_executions = AsyncMock(side_effect=NotFoundError("Task not found."))

    assert (await client.get("/api/v1/executions/7")).status_code == 404
    assert (await client.get("/api/v1/tasks/3/executions")).status_code == 404


@pytest.mark.asyncio
async def test_ids_are_validated(client):
    assert (await client.get("/api/v1/executions/0")).status_code == 422
    assert (await client.get("/api/v1/tasks/abc/executions")).status_code == 422


@pytest.mark.asyncio
async def test_every_route_requires_a_token(service):
    app = create_app()
    app.dependency_overrides[get_execution_service] = lambda: service  # real auth stays
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        responses = [
            await http.post("/api/v1/tasks/3/executions", json={"input_prompt": "hi"}),
            await http.get("/api/v1/tasks/3/executions"),
            await http.get("/api/v1/executions/7"),
        ]
    assert [r.status_code for r in responses] == [401, 401, 401]


# ------------------------------------------------------------------- service ownership
def _ownership_service(execution: Execution | None, task: Task | None) -> ExecutionService:
    service = ExecutionService(MagicMock(), asyncio.Queue(), asyncio.Queue())
    service.execution_repository.get_execution = AsyncMock(return_value=execution)
    service.task_service.tasks.get = AsyncMock(return_value=task)  # read by TaskService.get_owned
    return service


@pytest.mark.asyncio
async def test_get_owned_execution_returns_the_callers_execution():
    execution = _execution()
    service = _ownership_service(execution, Task(id=3, user_id=ALICE.id, name="t"))

    assert await service.get_owned_execution(ALICE, 7) is execution


@pytest.mark.asyncio
@pytest.mark.parametrize("owner_id", [None, 99])  # missing execution / someone else's task
async def test_get_owned_execution_hides_other_users_executions(owner_id):
    execution = None if owner_id is None else _execution()
    service = _ownership_service(execution, Task(id=3, user_id=owner_id or 1, name="t"))

    with pytest.raises(NotFoundError, match="Execution not found"):
        await service.get_owned_execution(ALICE, 7)


@pytest.mark.asyncio
async def test_list_executions_checks_task_ownership_first():
    service = _ownership_service(None, None)
    service.task_service.get_owned = AsyncMock(side_effect=NotFoundError("Task not found."))
    service.execution_repository.list_summaries = AsyncMock()

    with pytest.raises(NotFoundError):
        await service.list_executions(ALICE, 3, PaginationParams())
    service.execution_repository.list_summaries.assert_not_awaited()
