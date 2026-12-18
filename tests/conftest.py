"""Test fixtures.

Tests run against a real PostgreSQL database (``TEST_DATABASE_URL``), created on demand,
so constraints, cascades and JSONB behave exactly as in production. Tables are truncated
after every test. The application is pointed at the test database *before* it is imported.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import asyncpg
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://agent:agent@localhost:5432/agent_platform_test"
)
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["ENVIRONMENT"] = "test"
os.environ["SECRET_KEY"] = "test-secret-key-for-pytest-only-0123456789abcdef"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["CORS_ORIGINS"] = "http://localhost:3000"
# Users' own API keys and ChatGPT tokens are stored encrypted; a fixed test-only Fernet key.
os.environ["TOKEN_ENCRYPTION_KEY"] = "dGVzdC1vbmx5LWZlcm5ldC1rZXktMDEyMzQ1Njc4OSE="

from app.core.config import get_settings  # noqa: E402
from app.db import session as session_module  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.engine.providers.adapters.openai import OpenAIAdapter  # noqa: E402
from app.main import create_app  # noqa: E402

PASSWORD = "Sup3rSecret!"
TABLES = (
    "users, agents, tasks, model_catalog, executions, revoked_tokens, chatgpt_connections, "
    "app_settings, provider_credentials"
)


async def create_database_if_missing(url: str) -> None:
    parsed = make_url(url)
    conn = await asyncpg.connect(
        user=parsed.username,
        password=parsed.password,
        host=parsed.host,
        port=parsed.port or 5432,
        database="postgres",
    )
    try:
        exists = await conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1", parsed.database
        )
        if not exists:
            await conn.execute(f'CREATE DATABASE "{parsed.database}"')
    finally:
        await conn.close()


async def _reset_schema() -> None:
    await create_database_if_missing(TEST_DATABASE_URL)
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def _database_schema() -> None:
    asyncio.run(_reset_schema())


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    # NullPool: no connection is ever shared across the per-test event loops.
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    yield engine
    async with engine.begin() as conn:
        await conn.exec_driver_sql(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
    await engine.dispose()


@pytest.fixture
def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def db_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def client(
    session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    # The *real* get_session dependency runs (so rollback behaviour is exercised); only the
    # factory behind it is swapped for one bound to the test engine.
    monkeypatch.setattr(session_module, "get_session_factory", lambda: session_factory)
    app = create_app()
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


@pytest.fixture
def settings():
    return get_settings()


# ------------------------------------------------------------------------------ helpers
AuthHeaders = dict[str, str]
UserFactory = Callable[..., Awaitable[AuthHeaders]]


@pytest.fixture
def make_user(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> UserFactory:
    async def _make(
        email: str = "alice@example.com", password: str = PASSWORD, *, catalog: bool = True
    ) -> AuthHeaders:
        resp = await client.post(
            "/api/v1/auth/register", json={"email": email, "password": password}
        )
        assert resp.status_code == 201, resp.text
        if catalog:
            await seed_catalog_for(session_factory, resp.json()["id"])
        resp = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert resp.status_code == 200, resp.text
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    return _make


@pytest_asyncio.fixture
async def alice(make_user: UserFactory) -> AuthHeaders:
    return await make_user("alice@example.com")


@pytest_asyncio.fixture
async def bob(make_user: UserFactory) -> AuthHeaders:
    return await make_user("bob@example.com")


def agent_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "Researcher",
        "description": "Finds things out",
        "provider": "anthropic",
        "model": "claude-sonnet-4-6",
        "system_prompt": "You are a careful researcher.",
        "config": {"max_tokens": 2048},
    }
    payload.update(overrides)
    return payload


async def create_agent(
    client: AsyncClient, headers: AuthHeaders, **overrides: Any
) -> dict[str, Any]:
    resp = await client.post("/api/v1/agents", json=agent_payload(**overrides), headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def create_task(
    client: AsyncClient, headers: AuthHeaders, **overrides: Any
) -> dict[str, Any]:
    payload = {"name": "Summarise report", **overrides}
    resp = await client.post("/api/v1/tasks", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def set_task_status(
    session_factory: async_sessionmaker[AsyncSession], task_id: int, status: str
) -> None:
    """Put a task in a status directly in the database (clients can no longer set it)."""
    from sqlalchemy import update

    from app.models.task import Task

    async with session_factory() as session:
        await session.execute(update(Task).where(Task.id == task_id).values(status=status))
        await session.commit()
def _test_catalog() -> tuple[Any, ...]:
    """The models every test user starts with (catalogs are per user; there are no seeds)."""
    from app.schemas.providers import ModelInfo, ParameterRule

    sampling = {
        "temperature": ParameterRule(type="number", min=0, max=2),
        "top_p": ParameterRule(type="number", min=0, max=1),
    }
    return (
        ModelInfo(
            provider_name="openai", model_name="gpt-4o", context_window=128_000,
            max_output_tokens=16_384, supports_tools=True, supports_vision=True,
            parameters=sampling,
        ),
        ModelInfo(
            provider_name="anthropic", model_name="claude-sonnet-4-6", context_window=200_000,
            max_output_tokens=64_000, supports_tools=True, supports_vision=True,
        ),
        ModelInfo(provider_name="anthropic", model_name="claude-opus-4-6"),
        # A permissive test model: every common parameter is accepted.
        ModelInfo(
            provider_name="p", model_name="m",
            parameters={
                **sampling,
                "stop_sequences": ParameterRule(type="string_list"),
                "seed": ParameterRule(type="integer"),
                "tools_hint": ParameterRule(type="string_list"),
            },
        ),
    )


TEST_API_KEY = "sk-test-key-0000abcd"


async def seed_catalog_for(
    session_factory: async_sessionmaker[AsyncSession], user_id: int, *, connect: bool = True
) -> None:
    """Give the user the test catalog and, with ``connect``, an OpenAI connection with a
    saved (test) API key, so their OpenAI models are listed and their runs get a key."""
    from app.core.token_crypto import get_token_cipher
    from app.models.provider_credential import ProviderCredential
    from app.repositories.modelcatalog import ModelCatalogRepository

    async with session_factory() as session:
        repository = ModelCatalogRepository(session)
        for model in _test_catalog():
            await repository.create(user_id, model, source="manual")
        if connect:
            session.add(
                ProviderCredential(
                    user_id=user_id,
                    provider_name="openai",
                    api_key=get_token_cipher().encrypt(TEST_API_KEY),
                    key_hint=TEST_API_KEY[-4:],
                )
            )
        await session.commit()


def openai_adapter_with_user_key() -> OpenAIAdapter:
    """An OpenAIAdapter whose per-user client is a fake: set
    ``adapter.client.chat.completions.create`` and send requests with an access_token."""
    adapter = OpenAIAdapter()
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=None)))

    class _Session:
        async def __aenter__(self):
            return client

        async def __aexit__(self, *exc):
            return False

    adapter.user_client = lambda api_key: _Session()  # type: ignore[method-assign]
    adapter.client = client  # type: ignore[attr-defined]
    return adapter
