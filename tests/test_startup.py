"""Application startup wiring (lifespan), without a database or real providers."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from app import main
from app.db.instance_lock import InstanceLockTimeoutError
from app.engine.executionengine import ExecutionEngine
from app.engine.providers.factory import ProviderFactory
from app.harness.default_harness import DefaultHarness
from app.repositories.modelcatalog import ModelCatalogRepository
from app.schemas.providers import ModelInfo
from app.services.execution import ExecutionService
from app.workers.execution import ExecutionWorkers

_CATALOG = {
    (1, "openai", "gpt-4o", "api"): ModelInfo(provider_name="openai", model_name="gpt-4o"),
}


class _FakeSession:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    async def commit(self) -> None:
        self.calls.append("commit")


def _fake_instance_lock(calls: list[str], *, held_elsewhere: bool = False) -> type:
    class _Lock:
        def __init__(self, session_factory, *, wait_seconds: float) -> None:
            pass

        async def acquire(self) -> None:
            if held_elsewhere:
                raise InstanceLockTimeoutError("Another API process is running")
            calls.append("lock")

        async def release(self) -> None:
            calls.append("unlock")

    return _Lock


@pytest.mark.asyncio
async def test_lifespan_builds_and_exposes_the_execution_engine(monkeypatch):
    calls: list[str] = []

    async def fake_get_all_models(self):
        calls.append("load_catalog")
        return _CATALOG

    def fake_initialize_providers(self):
        calls.append("initialize_providers")
        return self.registry

    async def fake_recover(self):
        calls.append("recover_interrupted")
        return 0

    monkeypatch.setattr(main, "get_session_factory", lambda: lambda: _FakeSession(calls))
    monkeypatch.setattr(ModelCatalogRepository, "get_all_models", fake_get_all_models)
    monkeypatch.setattr(ProviderFactory, "initialize_providers", fake_initialize_providers)
    monkeypatch.setattr(ExecutionService, "recover_interrupted", fake_recover)
    monkeypatch.setattr(main, "InstanceLock", _fake_instance_lock(calls))
    monkeypatch.setattr(main, "dispose_engine", AsyncMock())

    app = main.create_app()
    async with app.router.lifespan_context(app):
        engine = app.state.execution_engine
        assert isinstance(engine, ExecutionEngine)
        assert isinstance(engine.harness, DefaultHarness)
        assert engine.harness.provider_registry is app.state.provider_registry
        assert engine.harness.model_catalog == _CATALOG
        assert isinstance(app.state.ready_queue, asyncio.Queue)
        assert isinstance(app.state.outcome_queue, asyncio.Queue)
        assert app.state.ready_queue is not app.state.outcome_queue
        # Workers run independently of requests and share the engine built here.
        workers = app.state.execution_workers
        assert isinstance(workers, ExecutionWorkers)
        assert workers.engine is engine
        assert workers.ready_queue is app.state.ready_queue
        assert workers.outcome_queue is app.state.outcome_queue
        # Workers refresh the harness's own catalog entries, not a copy.
        assert workers.model_catalog.entries is engine.harness.model_catalog
        assert len(workers.tasks) == workers.execution_worker_count + 1  # + outcome worker
        assert not any(task.done() for task in workers.tasks)

    # Shutdown stops every worker before the providers and database are closed.
    assert all(task.done() for task in workers.tasks)
    # The instance lock is taken before anything else and released last.
    assert calls == [
        "lock",
        "initialize_providers",
        "load_catalog",
        "recover_interrupted",
        "unlock",
    ]
    main.dispose_engine.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_second_process_fails_to_start_and_touches_nothing(monkeypatch):
    """Another API process holds the instance lock: no catalog load, no recovery, no workers."""
    calls: list[str] = []
    recover = AsyncMock(return_value=0)
    load_catalog = AsyncMock(return_value={})
    monkeypatch.setattr(main, "get_session_factory", lambda: lambda: _FakeSession(calls))
    monkeypatch.setattr(ModelCatalogRepository, "get_all_models", load_catalog)
    monkeypatch.setattr(ExecutionService, "recover_interrupted", recover)
    monkeypatch.setattr(main, "InstanceLock", _fake_instance_lock(calls, held_elsewhere=True))
    monkeypatch.setattr(main, "dispose_engine", AsyncMock())

    app = main.create_app()
    with pytest.raises(InstanceLockTimeoutError):
        async with app.router.lifespan_context(app):
            pass

    load_catalog.assert_not_awaited()
    recover.assert_not_awaited()
    assert not hasattr(app.state, "execution_workers")
    main.dispose_engine.assert_awaited_once()


@pytest.mark.asyncio
async def test_shutdown_closes_providers_and_database_even_if_stopping_workers_fails(
    monkeypatch,
):
    async def fake_get_all_models(self):
        return _CATALOG

    async def stop_fails(self):
        raise RuntimeError("stop failed")

    monkeypatch.setattr(main, "get_session_factory", lambda: lambda: _FakeSession([]))
    monkeypatch.setattr(ModelCatalogRepository, "get_all_models", fake_get_all_models)
    monkeypatch.setattr(ProviderFactory, "initialize_providers", lambda self: self.registry)
    monkeypatch.setattr(ExecutionWorkers, "stop", stop_fails)
    monkeypatch.setattr(ExecutionService, "recover_interrupted", AsyncMock(return_value=0))
    calls: list[str] = []
    monkeypatch.setattr(main, "InstanceLock", _fake_instance_lock(calls))
    monkeypatch.setattr(main, "dispose_engine", AsyncMock())

    app = main.create_app()
    with pytest.raises(RuntimeError, match="stop failed"):
        async with app.router.lifespan_context(app):
            close_all = AsyncMock()
            monkeypatch.setattr(app.state.provider_registry, "close_all", close_all)
            workers = app.state.execution_workers

    close_all.assert_awaited_once()
    assert calls == ["lock", "unlock"]
    main.dispose_engine.assert_awaited_once()
    for task in workers.tasks:  # stop() was replaced: end the real worker tasks here
        task.cancel()
    await asyncio.gather(*workers.tasks, return_exceptions=True)