"""Cross-cutting API behaviour: error envelope, request IDs, health, CORS, rollback via HTTP."""

import json
import logging

import pytest
from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import JsonFormatter
from app.main import create_app
from app.models import User
from app.services.auth import AuthService
from tests.conftest import PASSWORD

API = "/api/v1"


async def test_validation_error_envelope(client: AsyncClient):
    resp = await client.post(f"{API}/auth/register", json={"email": "bad", "password": "x"})
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "validation_error"
    assert {d["location"] for d in error["details"]} == {"body.email", "body.password"}
    assert error["request_id"] == resp.headers["x-request-id"]
    # submitted values (e.g. the password) are never echoed back
    assert all("input" not in detail for detail in error["details"])


async def test_404_and_405_use_the_same_envelope(client: AsyncClient):
    missing = await client.get(f"{API}/nope")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"
    wrong_method = await client.put(f"{API}/auth/login")
    assert wrong_method.status_code == 405
    assert wrong_method.json()["error"]["code"] == "method_not_allowed"


async def test_request_id_generated_and_echoed(client: AsyncClient):
    generated = await client.get(f"{API}/health")
    assert len(generated.headers["x-request-id"]) == 32

    echoed = await client.get(f"{API}/health", headers={"X-Request-ID": "trace-abc-12345"})
    assert echoed.headers["x-request-id"] == "trace-abc-12345"

    for hostile in ["short", "has spaces and ;;;", "x" * 200]:
        replaced = await client.get(f"{API}/health", headers={"X-Request-ID": hostile})
        assert replaced.headers["x-request-id"] != hostile


async def test_health_endpoints(client: AsyncClient):
    live = await client.get(f"{API}/health")
    assert live.status_code == 200 and live.json()["status"] == "ok"
    ready = await client.get(f"{API}/health/ready")
    assert ready.status_code == 200


async def test_readiness_reports_503_when_db_down(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    async def broken(self, *args, **kwargs):
        raise ConnectionError("db down")

    monkeypatch.setattr(AsyncSession, "execute", broken)
    resp = await client.get(f"{API}/health/ready")
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "service_unavailable"


async def test_cors_preflight_and_headers(client: AsyncClient):
    allowed = await client.options(
        f"{API}/tasks",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:3000"
    denied = await client.options(
        f"{API}/tasks",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in denied.headers


async def test_openapi_documents_every_spec_route(client: AsyncClient):
    schema = (await client.get("/openapi.json")).json()
    expected = {
        ("post", "/api/v1/auth/register"),
        ("post", "/api/v1/auth/login"),
        ("post", "/api/v1/auth/logout"),
        ("post", "/api/v1/users/me/password"),
        ("get", "/api/v1/users/me"),
        ("patch", "/api/v1/users/me"),
        ("delete", "/api/v1/users/me"),
        ("get", "/api/v1/users/me/tasks"),
        ("get", "/api/v1/users/me/agents"),
        ("post", "/api/v1/agents"),
        ("get", "/api/v1/agents"),
        ("get", "/api/v1/agents/{agent_id}"),
        ("patch", "/api/v1/agents/{agent_id}"),
        ("delete", "/api/v1/agents/{agent_id}"),
        ("get", "/api/v1/agents/{agent_id}/status"),
        ("get", "/api/v1/agents/{agent_id}/output"),
        ("get", "/api/v1/agents/{agent_id}/tasks"),
        ("post", "/api/v1/tasks"),
        ("get", "/api/v1/tasks"),
        ("get", "/api/v1/tasks/{task_id}"),
        ("patch", "/api/v1/tasks/{task_id}"),
        ("delete", "/api/v1/tasks/{task_id}"),
    }
    documented = {(m, p) for p, ops in schema["paths"].items() for m in ops}
    assert expected <= documented
    assert "BearerAuth" in schema["components"]["securitySchemes"]
    assert (await client.get("/docs")).status_code == 200


async def test_unhandled_exception_returns_500_envelope_without_leaking(
    session_factory, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    from app.db import session as session_module

    monkeypatch.setattr(session_module, "get_session_factory", lambda: session_factory)
    app = create_app()
    router = APIRouter()

    @router.get("/boom")
    async def boom():
        raise RuntimeError("secret internal detail")

    app.include_router(router)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        with caplog.at_level(logging.ERROR):
            resp = await http.get("/boom")
    assert resp.status_code == 500
    body = resp.json()["error"]
    assert body["code"] == "internal_error" and "secret" not in json.dumps(body)
    assert body["request_id"] == resp.headers["x-request-id"]
    assert any("unhandled exception" in r.message for r in caplog.records)


async def test_http_failure_after_flush_rolls_back(
    client: AsyncClient, session_factory, monkeypatch
):
    """If anything fails before the commit, the request persists nothing."""

    async def failing_commit(self):
        raise RuntimeError("disk full")

    monkeypatch.setattr(AsyncSession, "commit", failing_commit)
    resp = await client.post(
        f"{API}/auth/register", json={"email": "rollback@example.com", "password": PASSWORD}
    )
    assert resp.status_code == 500
    monkeypatch.undo()
    async with session_factory() as session:
        assert (await session.execute(select(func.count()).select_from(User))).scalar_one() == 0


async def test_concurrent_duplicate_registration_returns_conflict_not_500(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    """Simulate the race: the pre-check passes, the unique index then rejects the insert."""
    original = AuthService.__init__

    async def no_precheck(email):
        return None

    await client.post(
        f"{API}/auth/register", json={"email": "race@example.com", "password": PASSWORD}
    )

    def patched_init(self, session):
        original(self, session)
        self.users.get_by_email = no_precheck

    monkeypatch.setattr(AuthService, "__init__", patched_init)
    resp = await client.post(
        f"{API}/auth/register", json={"email": "race@example.com", "password": PASSWORD}
    )
    assert resp.status_code == 409


def test_json_log_format_includes_request_context():
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "hello %s", ("world",), None)
    record.status_code = 200
    line = json.loads(JsonFormatter().format(record))
    assert line["message"] == "hello world" and line["status_code"] == 200
    assert line["level"] == "INFO" and "timestamp" in line


async def test_request_log_contains_request_id(
    client: AsyncClient, caplog: pytest.LogCaptureFixture
):
    with caplog.at_level(logging.INFO, logger="app.request"):
        resp = await client.get(f"{API}/health")
    record = next(r for r in caplog.records if r.name == "app.request")
    assert record.status_code == 200 and record.path == f"{API}/health"
    assert resp.headers["x-request-id"]
