"""Execution pipeline and workers, without a database.

Service methods get a fake session injected, exactly as the workers inject real ones. The
repository's two atomic statements (SQL UPDATE ... RETURNING) - ``claim`` and
``_update_if_active``, which finishes an execution only while it is active - are replaced by
equivalent in-memory versions; the real statements, including races between independent
sessions, are covered against PostgreSQL in ``test_repositories.py``.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import asyncpg.exceptions as asyncpg_exceptions
import asyncpg.exceptions._base as asyncpg_client_errors
import pytest
from sqlalchemy.dialects.postgresql.asyncpg import AsyncAdapt_asyncpg_dbapi
from sqlalchemy.exc import DBAPIError, IntegrityError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

import app.models  # noqa: F401 - configures the mappers Execution needs
from app.core.exceptions import ConflictError
from app.db.base import utcnow
from app.engine.exceptions import OutputTruncatedError, RateLimitError
from app.models.enums import ExecutionStatus, TaskStatus
from app.models.execution import Execution
from app.models.task import Task
from app.repositories.execution import ExecutionRepository, _response_metadata
from app.repositories.modelcatalog import ModelCatalogRepository
from app.schemas.execution import Conversation, ExecutionContext
from app.schemas.providers import ModelInfo, ModelResponse
from app.services.execution import (
    INTERRUPTED_ERROR,
    ExecutionOutcome,
    ExecutionService,
    ModelCatalogCache,
    execution_error_from,
)
from app.services.task import TaskService
from app.workers import execution as workers_module
from app.workers.execution import (
    ExecutionWorkers,
    backoff_delay,
    is_transient_save_error,
    run_execution_worker,
    run_outcome_worker,
)

AGENT_CONFIG = {"name": "a", "provider": "openai", "model": "gpt-4o", "config": {}}


class _FakeSession:
    """Stands in for AsyncSession: ``get`` serves executions and tasks from dicts.

    Finishing an execution behaves like a transaction: the change is visible to this session at
    once, but reaches the shared rows only when ``commit`` succeeds; a failed commit (a test
    replacing ``commit``) or a rollback discards it, as PostgreSQL would.
    """

    def __init__(self, rows: dict[int, Execution], tasks: dict[int, Task] | None = None) -> None:
        self.rows = rows
        self.tasks = tasks if tasks is not None else {1: _task()}
        self.get = AsyncMock(
            side_effect=lambda model, entity_id, **_: (self.tasks if model is Task else rows).get(
                entity_id
            )
        )
        self.pending: list[tuple[Execution, dict]] = []
        self.flush = AsyncMock()
        self.commit = AsyncMock(side_effect=self.apply_pending)
        self.rollback = AsyncMock(side_effect=self.pending.clear)
        self.closed = False

    async def apply_pending(self) -> None:
        for row, changes in self.pending:
            for key, value in changes.items():
                setattr(row, key, value)
        self.pending.clear()

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def _owner_key(monkeypatch):
    """OpenAI runs use their owner's saved API key; these fake sessions hold none."""

    async def owner_api_key(self, owner_id):
        return "sk-test-owner-key"

    monkeypatch.setattr(ExecutionService, "_owner_api_key", owner_api_key)


@pytest.fixture(autouse=True)
def _in_memory_claim(monkeypatch):
    async def claim(self, execution_id):
        row = await self.session.get(Execution, execution_id)
        if row is None or row.status != ExecutionStatus.CREATED:
            return None
        row.status, row.started_at = ExecutionStatus.RUNNING, utcnow()
        return row

    async def update_if_active(self, execution_id, changes):
        row = await self.session.get(Execution, execution_id)
        if row is None or row.status not in (ExecutionStatus.CREATED, ExecutionStatus.RUNNING):
            return None
        self.session.pending.append((row, changes))  # saved by a successful commit only
        return SimpleNamespace(task_id=row.task_id, **changes)  # this session's view of it

    async def get_run_owner(self, task_id):
        task = await self.session.get(Task, task_id)
        return (task.user_id, "api_key", "api_key") if task is not None else None

    monkeypatch.setattr(ExecutionRepository, "claim", claim)
    monkeypatch.setattr(ExecutionRepository, "_update_if_active", update_if_active)
    monkeypatch.setattr(ExecutionRepository, "get_run_owner", get_run_owner)


def _task(status: TaskStatus = TaskStatus.PENDING) -> Task:
    return Task(id=1, user_id=7, name="t", status=status.value)


def _execution(
    execution_id: int = 1,
    prompt: str = "hi",
    status: ExecutionStatus = ExecutionStatus.CREATED,
    task_id: int = 1,
) -> Execution:
    return Execution(
        execution_id=execution_id,
        task_id=task_id,
        agent_id=1,
        agent_config=AGENT_CONFIG,
        input_prompt=prompt,
        status=status,
    )


def _service(session, ready=None, outcomes=None) -> ExecutionService:
    return ExecutionService(session, ready or asyncio.Queue(), outcomes or asyncio.Queue())


def _response(text: str) -> ModelResponse:
    return ModelResponse(
        model_name="gpt-4o-2024-08-06",
        task_output=text,
        input_tokens=11,
        output_tokens=7,
        stop_reason="end_turn",
        provider_request_id="req_1",
    )


def _engine(*, raises: BaseException | None = None, block: asyncio.Event | None = None):
    """Echoes the prompt upper-cased (and records it in the context), raises, or blocks."""
    engine = MagicMock()

    async def execute(*, context, agent, execution_input):
        if block is not None:
            await block.wait()
        if raises is not None:
            raise raises
        output = execution_input.upper()
        context.conversation_history.append(
            Conversation(input_prompt=execution_input, output_prompt=output)
        )
        return _response(output), context

    engine.execute = AsyncMock(side_effect=execute)
    return engine


# ------------------------------------------------------------------ create_execution
def _creating_service(session) -> ExecutionService:
    service = _service(session)
    service.task_service.get_owned = AsyncMock(return_value=MagicMock(id=1, agent_id=9))
    # Must not be used: the unique index alone decides (a pre-check would race a finishing run).
    service.execution_repository.has_active_execution = AsyncMock(
        side_effect=AssertionError("create_execution must not pre-check")
    )
    agent = MagicMock(
        id=9, description=None, system_prompt=None, config={}, provider="openai", model="gpt-4o"
    )
    agent.name = "a"
    service.agent_repository.get = AsyncMock(return_value=agent)
    # The per-user limit is tested against PostgreSQL (test_executions.py); here: under it.
    service.user_repository.lock = AsyncMock()
    service.execution_repository.count_active_for_user = AsyncMock(return_value=0)
    return service


@pytest.mark.asyncio
async def test_create_execution_stores_the_prompt_commits_then_enqueues_the_id():
    order: list[str] = []
    session = _FakeSession({}, {1: _task(TaskStatus.COMPLETED)})
    session.commit = AsyncMock(side_effect=lambda: order.append("commit"))
    service = _creating_service(session)

    async def create(**kwargs):
        order.append("create")
        assert kwargs["input_prompt"] == "hello"
        return _execution(42, prompt="hello")

    service.execution_repository.create_execution = AsyncMock(side_effect=create)

    execution = await service.create_execution(MagicMock(id=7), task_id=1, execution_input="hello")

    assert execution.execution_id == 42
    assert order == ["create", "commit"]
    assert session.tasks[1].status == "pending"  # a finished task is re-run: back to pending
    assert service.ready_queue.get_nowait() == 42  # only the id travels; the prompt is on the row


@pytest.mark.asyncio
async def test_a_create_rejected_by_the_unique_index_is_a_409():
    session = _FakeSession({})
    service = _creating_service(session)  # the task has an active execution
    orig = Exception('duplicate key violates "uq_executions_one_active_per_task"')
    service.execution_repository.create_execution = AsyncMock(
        side_effect=IntegrityError("INSERT", {}, orig)
    )

    with pytest.raises(ConflictError):
        await service.create_execution(MagicMock(id=7), task_id=1, execution_input="hello")

    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()
    assert service.ready_queue.empty()


# --------------------------------------------------------------------- run_execution
@pytest.mark.asyncio
async def test_run_execution_claims_runs_and_queues_the_outcome():
    execution = _execution(prompt="hello")
    session = _FakeSession({1: execution})
    service = _service(session)
    engine = _engine()

    await service.run_execution(1, engine)

    assert engine.execute.await_args.kwargs["execution_input"] == "hello"  # prompt from the row
    assert execution.status is ExecutionStatus.RUNNING and execution.started_at is not None
    assert session.tasks[1].status == "in_progress"  # via TaskService, same commit
    session.commit.assert_awaited_once()  # committed before the model call
    outcome = service.outcome_queue.get_nowait()
    assert outcome.error is None and outcome.response.task_output == "HELLO"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rows", [{}, {1: _execution(status=ExecutionStatus.RUNNING)}], ids=["missing", "taken"]
)
async def test_run_execution_skips_what_it_cannot_claim(rows):
    service = _service(_FakeSession(rows))
    engine = _engine()

    await service.run_execution(1, engine)

    engine.execute.assert_not_awaited()
    assert service.outcome_queue.empty()


@pytest.mark.asyncio
async def test_run_execution_turns_engine_errors_into_structured_failures():
    service = _service(_FakeSession({1: _execution()}))
    error = OutputTruncatedError("openai", "gpt-4o", stop_reason="max_tokens")

    await service.run_execution(1, _engine(raises=error))

    outcome = service.outcome_queue.get_nowait()
    assert outcome.response is None
    assert outcome.error.code == "output_truncated"
    assert outcome.error.details["stop_reason"] == "max_tokens"


@pytest.mark.asyncio
async def test_a_failure_before_the_model_call_still_queues_a_failure(monkeypatch):
    async def broken_claim(self, execution_id):
        raise RuntimeError("database went away")

    monkeypatch.setattr(ExecutionRepository, "claim", broken_claim)
    session = _FakeSession({1: _execution()})
    service = _service(session)
    engine = _engine()

    await service.run_execution(1, engine)

    engine.execute.assert_not_awaited()
    session.rollback.assert_awaited_once()
    outcome = service.outcome_queue.get_nowait()
    assert (outcome.execution_id, outcome.error.code) == (1, "internal_error")


@pytest.mark.asyncio
async def test_a_run_cancelled_by_shutdown_is_recorded_as_interrupted():
    service = _service(_FakeSession({1: _execution()}))
    run = asyncio.create_task(service.run_execution(1, _engine(block=asyncio.Event())))
    await asyncio.sleep(0.01)  # now waiting inside the model call

    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run

    outcome = service.outcome_queue.get_nowait()
    assert outcome.error == INTERRUPTED_ERROR and outcome.cancelled


@pytest.mark.asyncio
async def test_a_run_cancelled_while_being_claimed_is_recorded_as_interrupted(monkeypatch):
    async def slow_claim(self, execution_id):
        await asyncio.Event().wait()  # the claim's round trip to the database

    monkeypatch.setattr(ExecutionRepository, "claim", slow_claim)
    service = _service(_FakeSession({1: _execution()}))
    run = asyncio.create_task(service.run_execution(1, _engine()))
    await asyncio.sleep(0.01)

    run.cancel()
    with pytest.raises(asyncio.CancelledError):  # the cancellation is not swallowed
        await run

    assert service.outcome_queue.qsize() == 1
    outcome = service.outcome_queue.get_nowait()
    assert outcome.error == INTERRUPTED_ERROR and outcome.cancelled


@pytest.mark.asyncio
async def test_a_failed_start_queues_its_outcome_even_if_the_rollback_fails(monkeypatch):
    async def broken_claim(self, execution_id):
        raise RuntimeError("database went away")

    monkeypatch.setattr(ExecutionRepository, "claim", broken_claim)
    session = _FakeSession({1: _execution()})
    session.rollback = AsyncMock(side_effect=RuntimeError("connection closed"))
    service = _service(session)

    await service.run_execution(1, _engine())  # does not raise

    assert service.outcome_queue.qsize() == 1
    assert service.outcome_queue.get_nowait().error.code == "internal_error"


@pytest.mark.asyncio
async def test_a_run_over_its_time_limit_fails_with_execution_timeout():
    service = _service(_FakeSession({1: _execution()}))

    await service.run_execution(1, _engine(block=asyncio.Event()), time_limit=0.05)

    outcome = service.outcome_queue.get_nowait()
    assert outcome.error.code == "execution_timeout"
    assert outcome.error.retryable is True and "0.05 seconds" in outcome.error.message


@pytest.mark.asyncio
async def test_an_unusable_answer_keeps_its_partial_output_and_usage():
    execution = _execution()
    session = _FakeSession({1: execution})
    service = _service(session)
    partial = _response("half an ans")
    error = OutputTruncatedError(
        "openai",
        "gpt-4o",
        stop_reason="max_tokens",
        partial_output=partial.task_output,
        response=partial,
    )

    await service.run_execution(1, _engine(raises=error))
    outcome = service.outcome_queue.get_nowait()
    await service.save_outcome(outcome)

    assert outcome.response is partial and outcome.error.code == "output_truncated"
    assert execution.status is ExecutionStatus.FAILED
    assert execution.final_output == "half an ans"
    assert (execution.input_tokens, execution.output_tokens) == (11, 7)
    assert execution.provider_request_id == "req_1"


@pytest.mark.asyncio
async def test_nul_characters_in_model_output_are_stripped_before_saving():
    execution = _execution(status=ExecutionStatus.RUNNING)
    session = _FakeSession({1: execution}, {1: _task(TaskStatus.IN_PROGRESS)})
    context = ExecutionContext(
        execution_id=1,
        conversation_history=[Conversation(input_prompt="hi", output_prompt="a\x00b")],
    )

    await _service(session).save_outcome(
        ExecutionOutcome(1, response=_response("a\x00b"), context=context)
    )

    assert execution.final_output == "ab"
    assert execution.execution_context["conversation_history"][0]["output_prompt"] == "ab"
    assert execution.status is ExecutionStatus.COMPLETED


def test_execution_error_uses_the_api_error_codes():
    rate_limited = execution_error_from(RateLimitError("openai", retry_after=20.0))
    assert rate_limited.code == "provider_rate_limited"
    assert rate_limited.retryable is True
    assert rate_limited.details["retry_after"] == 20.0

    unexpected = execution_error_from(KeyError("boom"))
    assert (unexpected.code, unexpected.error_type) == ("internal_error", "KeyError")


# ------------------------------------------------------------- shared model catalog
@pytest.mark.asyncio
async def test_overlapping_catalog_refreshes_cannot_leave_an_older_value(monkeypatch):
    """Worker A reads the catalog just before a change commits, worker B just after.

    A's answer arrives last. Without the lock A would then overwrite B's newer value, and
    the next run would use the outdated entry; with it, B reads only after A has written.
    """
    key = (1, "p", "m", "api")
    old, new = ModelInfo(provider_name="p", model_name="m"), ModelInfo(
        provider_name="p", model_name="m", context_window=1_000
    )
    catalog = ModelCatalogCache({key: old})
    a_is_reading, a_may_answer = asyncio.Event(), asyncio.Event()
    reads: list[str] = []

    async def get_model(self, owner_id, provider_name, model_name, access="api"):
        if not reads:  # worker A: saw the catalog before the change, answers late
            reads.append("A")
            a_is_reading.set()
            await a_may_answer.wait()
            return old
        reads.append("B")  # worker B: after the change
        return new

    monkeypatch.setattr(ModelCatalogRepository, "get_model", get_model)
    agent = SimpleNamespace(owner_id=1, access="api", provider="p", model="m")
    worker_a, worker_b = (
        ExecutionService(_FakeSession({}), asyncio.Queue(), asyncio.Queue(), model_catalog=catalog)
        for _ in range(2)
    )

    a = asyncio.create_task(worker_a._refresh_catalog_entry(agent))
    await asyncio.wait_for(a_is_reading.wait(), timeout=1)
    b = asyncio.create_task(worker_b._refresh_catalog_entry(agent))
    await asyncio.sleep(0.05)
    assert reads == ["A"]  # B waits for A's refresh to finish before reading
    a_may_answer.set()
    await asyncio.wait_for(asyncio.gather(a, b), timeout=1)

    assert reads == ["A", "B"]
    assert catalog.entries[key] == new  # the latest value read is the one kept


# ---------------------------------------------------------------------- save_outcome
@pytest.mark.asyncio
async def test_save_outcome_stores_the_response_usage_and_task_status():
    execution = _execution(status=ExecutionStatus.RUNNING)
    session = _FakeSession({1: execution}, {1: _task(TaskStatus.IN_PROGRESS)})
    context = ExecutionContext(execution_id=1)

    await _service(session).save_outcome(
        ExecutionOutcome(1, response=_response("done"), context=context)
    )

    assert execution.status is ExecutionStatus.COMPLETED
    assert execution.final_output == "done"
    assert (execution.input_tokens, execution.output_tokens) == (11, 7)
    assert execution.stop_reason == "end_turn"
    assert execution.response_model == "gpt-4o-2024-08-06"
    assert execution.provider_request_id == "req_1"
    assert session.tasks[1].status == "completed"
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_save_outcome_stores_the_failure():
    execution = _execution(status=ExecutionStatus.RUNNING)
    session = _FakeSession({1: execution}, {1: _task(TaskStatus.IN_PROGRESS)})

    await _service(session).save_outcome(
        ExecutionOutcome(1, error=execution_error_from(RateLimitError("openai")))
    )

    assert execution.status is ExecutionStatus.FAILED
    assert execution.error["code"] == "provider_rate_limited"
    assert execution.final_output is None
    assert session.tasks[1].status == "failed"


@pytest.mark.asyncio
async def test_an_interrupted_outcome_is_saved_as_cancelled_not_failed():
    execution = _execution(status=ExecutionStatus.RUNNING)
    session = _FakeSession({1: execution}, {1: _task(TaskStatus.IN_PROGRESS)})
    context = ExecutionContext(execution_id=1)

    await _service(session).save_outcome(ExecutionOutcome.interrupted(1, context))

    assert execution.status is ExecutionStatus.CANCELLED
    assert execution.error["code"] == "interrupted"  # the reason is kept
    assert execution.execution_context == context.model_dump(mode="json")
    assert execution.completed_at is not None
    assert session.tasks[1].status == "cancelled"
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome",
    [
        ExecutionOutcome(1, response=_response("late result")),
        ExecutionOutcome(1, error=execution_error_from(RateLimitError("openai"))),
        ExecutionOutcome.interrupted(1),
    ],
    ids=["result", "failure", "cancellation"],
)
async def test_a_finished_execution_is_never_overwritten(outcome, caplog):
    execution = _execution(status=ExecutionStatus.COMPLETED)
    execution.final_output = "the real answer"
    session = _FakeSession({1: execution}, {1: _task(TaskStatus.COMPLETED)})

    with caplog.at_level(logging.INFO):
        await _service(session).save_outcome(outcome)

    assert execution.status is ExecutionStatus.COMPLETED
    assert execution.final_output == "the real answer" and execution.error is None
    assert session.tasks[1].status == "completed"  # the task is left alone too
    session.commit.assert_not_awaited()
    assert "already finished" in caplog.text


@pytest.mark.asyncio
async def test_saving_the_same_outcome_twice_changes_nothing_the_second_time(caplog):
    execution = _execution(status=ExecutionStatus.RUNNING)
    tasks = {1: _task(TaskStatus.IN_PROGRESS)}
    outcome = ExecutionOutcome(1, response=_response("once"))

    await _service(_FakeSession({1: execution}, tasks)).save_outcome(outcome)
    completed_at = execution.completed_at
    with caplog.at_level(logging.INFO):
        await _service(_FakeSession({1: execution}, tasks)).save_outcome(outcome)

    assert execution.status is ExecutionStatus.COMPLETED and execution.final_output == "once"
    assert execution.completed_at == completed_at
    assert tasks[1].status == "completed"
    assert "unexpected task status transition" not in caplog.text  # task not moved again


@pytest.mark.asyncio
async def test_an_outcome_for_a_deleted_execution_is_skipped(caplog):
    session = _FakeSession({})

    with caplog.at_level(logging.WARNING):
        await _service(session).save_outcome(ExecutionOutcome(1, response=_response("x")))

    session.commit.assert_not_awaited()
    assert "vanished" in caplog.text


# -------------------------------------------------------------- TaskService transitions
@pytest.mark.asyncio
async def test_task_service_skips_an_impossible_transition(caplog):
    session = _FakeSession({}, {1: _task(TaskStatus.COMPLETED)})

    with caplog.at_level(logging.ERROR):
        await TaskService(session).record_execution_status(1, ExecutionStatus.RUNNING)

    assert session.tasks[1].status == "completed"  # completed -> in_progress is not allowed
    assert "unexpected task status transition" in caplog.text


# --------------------------------------------------------------------------- workers
def _factory(rows, tasks, sessions: list):
    def session_factory():
        session = _FakeSession(rows, tasks)
        sessions.append(session)
        return session

    return session_factory


@pytest.mark.asyncio
async def test_workers_run_queued_executions_in_their_own_sessions():
    rows = {1: _execution(1, prompt="first"), 2: _execution(2, prompt="second", task_id=2)}
    tasks = {1: _task(), 2: Task(id=2, user_id=7, name="t2", status="pending")}
    sessions: list[_FakeSession] = []
    ready: asyncio.Queue[int] = asyncio.Queue()
    outcomes: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
    engine = _engine()
    workers = ExecutionWorkers(
        ready, outcomes, engine=engine, session_factory=_factory(rows, tasks, sessions)
    )
    workers.start()
    try:
        await ready.put(1)
        await ready.put(2)
        await asyncio.wait_for(ready.join(), timeout=5)
        await asyncio.wait_for(outcomes.join(), timeout=5)
    finally:
        await workers.stop()

    assert [rows[i].final_output for i in (1, 2)] == ["FIRST", "SECOND"]
    assert [tasks[i].status for i in (1, 2)] == ["completed", "completed"]
    assert len(sessions) == 4 and all(s.closed for s in sessions)  # 2 runs + 2 saves
    assert all(task.done() for task in workers.tasks)


@pytest.mark.asyncio
async def test_outcome_worker_retries_a_failed_save():
    rows = {1: _execution(status=ExecutionStatus.RUNNING)}
    attempts: list[int] = []

    def flaky_factory():
        attempts.append(1)
        session = _FakeSession(rows, {1: _task(TaskStatus.IN_PROGRESS)})
        if len(attempts) < 3:
            session.commit = AsyncMock(side_effect=RuntimeError("connection reset"))
        return session

    outcomes: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
    worker = asyncio.create_task(
        run_outcome_worker(asyncio.Queue(), outcomes, session_factory=flaky_factory, retry_delay=0)
    )
    try:
        await outcomes.put(ExecutionOutcome(1, response=_response("ok")))
        await asyncio.wait_for(outcomes.join(), timeout=5)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    assert len(attempts) == 3 and rows[1].final_output == "ok"


@pytest.mark.asyncio
async def test_an_unsaveable_outcome_is_logged_not_lost(caplog):
    def broken_factory():
        session = _FakeSession({1: _execution(status=ExecutionStatus.RUNNING)})
        session.commit = AsyncMock(side_effect=RuntimeError("database down"))
        return session

    outcomes: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
    worker = asyncio.create_task(
        run_outcome_worker(
            asyncio.Queue(), outcomes, session_factory=broken_factory, attempts=2, retry_delay=0
        )
    )
    try:
        with caplog.at_level(logging.ERROR):
            await outcomes.put(ExecutionOutcome(1, response=_response("precious")))
            await asyncio.wait_for(outcomes.join(), timeout=5)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    record = next(r for r in caplog.records if "could not be saved" in r.getMessage())
    assert record.execution_id == 1 and record.final_output == "precious"


@pytest.mark.asyncio
async def test_a_database_outage_gets_the_longer_retry_window():
    rows = {1: _execution(status=ExecutionStatus.RUNNING)}
    attempts: list[int] = []

    def outage_factory():
        attempts.append(1)
        session = _FakeSession(rows, {1: _task(TaskStatus.IN_PROGRESS)})
        if len(attempts) <= 5:  # more failures than the 3 attempts other errors get
            session.commit = AsyncMock(
                side_effect=OperationalError("COMMIT", {}, ConnectionRefusedError())
            )
        return session

    outcomes: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
    worker = asyncio.create_task(
        run_outcome_worker(asyncio.Queue(), outcomes, session_factory=outage_factory, retry_delay=0)
    )
    try:
        await outcomes.put(ExecutionOutcome(1, response=_response("survived")))
        await asyncio.wait_for(outcomes.join(), timeout=5)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    assert len(attempts) == 6 and rows[1].final_output == "survived"


def test_only_connection_problems_count_as_transient_save_errors():
    assert is_transient_save_error(OperationalError("SELECT 1", {}, OSError()))
    assert is_transient_save_error(ConnectionResetError())
    assert not is_transient_save_error(RuntimeError("bug"))
    assert not is_transient_save_error(IntegrityError("INSERT", {}, Exception()))


class _PgError(Exception):
    """Like asyncpg's adapted error: carries the SQLSTATE."""

    def __init__(self, sqlstate: str) -> None:
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


def test_pool_timeouts_and_unavailable_sqlstates_count_as_transient():
    # SQLAlchemy's pool timeout is not a builtin TimeoutError.
    assert is_transient_save_error(PoolTimeoutError("QueuePool limit reached"))
    for sqlstate in ("57P03", "53300", "08006", "57P01"):  # starting up, too many connections...
        assert is_transient_save_error(DBAPIError("COMMIT", {}, _PgError(sqlstate))), sqlstate
    assert not is_transient_save_error(DBAPIError("UPDATE", {}, _PgError("22001")))  # too long
    assert not is_transient_save_error(DBAPIError("UPDATE", {}, Exception("no sqlstate")))


def test_a_value_the_driver_refuses_is_not_transient():
    # asyncpg's client-side DataError (e.g. an int out of int32 range) subclasses its
    # InterfaceError and ValueError; the dialect reports it as InterfaceError, raised from it.
    driver_error = asyncpg_client_errors.DataError("value out of int32 range")
    try:
        raise AsyncAdapt_asyncpg_dbapi.InterfaceError(str(driver_error)) from driver_error
    except AsyncAdapt_asyncpg_dbapi.InterfaceError as adapted:
        wrapped = InterfaceError("UPDATE", {}, adapted)
    assert not is_transient_save_error(wrapped)
    # A real lost connection still is transient.
    lost = asyncpg_exceptions.ConnectionDoesNotExistError("connection was closed")
    try:
        raise AsyncAdapt_asyncpg_dbapi.InterfaceError(str(lost)) from lost
    except AsyncAdapt_asyncpg_dbapi.InterfaceError as adapted:
        assert is_transient_save_error(InterfaceError("UPDATE", {}, adapted))


def test_the_backoff_never_overflows_however_long_the_outage():
    assert backoff_delay(1, 1.0, 30.0) == 1.0
    assert backoff_delay(4, 1.0, 30.0) == 8.0
    assert backoff_delay(5_000, 1.0, 30.0) == 30.0  # 2**4999 as a float would overflow


@pytest.mark.asyncio
async def test_the_outcome_worker_survives_an_unexpected_error(monkeypatch, caplog):
    calls: list[int] = []

    async def broken_then_ok(outcome, *args, **kwargs):
        calls.append(outcome.execution_id)
        if outcome.execution_id == 1:
            raise OverflowError("bug")
        return True

    monkeypatch.setattr(workers_module, "save_with_retry", broken_then_ok)
    outcomes: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
    worker = asyncio.create_task(
        run_outcome_worker(asyncio.Queue(), outcomes, session_factory=lambda: None)
    )
    try:
        with caplog.at_level(logging.ERROR):
            await outcomes.put(ExecutionOutcome(1, response=_response("first")))
            await outcomes.put(ExecutionOutcome(2, response=_response("second")))
            await asyncio.wait_for(outcomes.join(), timeout=5)
        assert not worker.done()  # still serving
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    assert calls == [1, 2]
    logged = next(r for r in caplog.records if "could not be saved" in r.getMessage())
    assert logged.execution_id == 1 and logged.final_output == "first"


def test_token_counts_beyond_the_column_are_stored_as_unknown():
    response = _response("ok").model_copy(update={"input_tokens": 2**31, "output_tokens": 5})
    metadata = _response_metadata(response)
    assert metadata["input_tokens"] is None and metadata["output_tokens"] == 5


def _failing_then_ok(rows, failures: list[BaseException], attempts: list[int]):
    """A session factory whose commits raise ``failures`` in order, then succeed."""

    def factory():
        attempts.append(1)
        session = _FakeSession(rows, {1: _task(TaskStatus.IN_PROGRESS)})
        if len(attempts) <= len(failures):
            session.commit = AsyncMock(side_effect=failures[len(attempts) - 1])
        return session

    return factory


async def _save_one(factory, outcome: ExecutionOutcome, **options) -> None:
    outcomes: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
    worker = asyncio.create_task(
        run_outcome_worker(
            asyncio.Queue(), outcomes, session_factory=factory, retry_delay=0, **options
        )
    )
    try:
        await outcomes.put(outcome)
        await asyncio.wait_for(outcomes.join(), timeout=5)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


def _outage() -> OperationalError:
    return OperationalError("COMMIT", {}, ConnectionRefusedError())


@pytest.mark.asyncio
async def test_an_outage_is_retried_until_the_database_is_back():
    rows = {1: _execution(status=ExecutionStatus.RUNNING)}
    attempts: list[int] = []
    # Far more than the old 10-attempt window: by default transient errors never give up.
    factory = _failing_then_ok(rows, [_outage() for _ in range(25)], attempts)

    await _save_one(factory, ExecutionOutcome(1, response=_response("survived")))

    assert len(attempts) == 26 and rows[1].final_output == "survived"


@pytest.mark.asyncio
async def test_one_other_error_after_an_outage_does_not_end_the_retries():
    rows = {1: _execution(status=ExecutionStatus.RUNNING)}
    attempts: list[int] = []
    # Before: the 4th attempt hit "attempt >= 3" for a non-transient error and gave up.
    failures = [_outage() for _ in range(4)] + [RuntimeError("odd blip")]
    factory = _failing_then_ok(rows, failures, attempts)

    await _save_one(factory, ExecutionOutcome(1, response=_response("kept")))

    assert len(attempts) == 6 and rows[1].final_output == "kept"
    assert rows[1].status == ExecutionStatus.COMPLETED


@pytest.mark.asyncio
async def test_an_unsaveable_result_still_finishes_the_execution_and_frees_its_task(caplog):
    rows = {1: _execution(status=ExecutionStatus.RUNNING)}
    tasks = {1: _task(TaskStatus.IN_PROGRESS)}
    attempts: list[int] = []

    def factory():
        # The full outcome is rejected (e.g. a value the column refuses); the stand-in saves.
        # A failed attempt gets its own task copy: the fake applies task changes at once, and
        # PostgreSQL would roll them back with the failed commit.
        attempts.append(1)
        if len(attempts) <= 2:
            session = _FakeSession(rows, {1: _task(TaskStatus.IN_PROGRESS)})
            session.commit = AsyncMock(side_effect=DBAPIError("UPDATE", {}, _PgError("22001")))
            return session
        return _FakeSession(rows, tasks)

    with caplog.at_level(logging.WARNING):
        await _save_one(factory, ExecutionOutcome(1, response=_response("precious")), attempts=2)

    assert len(attempts) == 3
    assert rows[1].status == ExecutionStatus.FAILED  # no longer active: the task can run again
    assert rows[1].error["code"] == "outcome_not_saved"
    assert rows[1].final_output is None
    assert tasks[1].status == TaskStatus.FAILED.value
    logged = next(r for r in caplog.records if "could not be saved" in r.getMessage())
    assert logged.final_output == "precious"  # the real result is in the log


@pytest.mark.asyncio
async def test_an_unsaveable_cancellation_falls_back_to_a_bare_cancellation():
    rows = {1: _execution(status=ExecutionStatus.RUNNING)}
    attempts: list[int] = []
    factory = _failing_then_ok(rows, [RuntimeError("bad context")] * 2, attempts)
    context = ExecutionContext(execution_id=1)

    await _save_one(factory, ExecutionOutcome.interrupted(1, context=context), attempts=2)

    assert rows[1].status == ExecutionStatus.CANCELLED
    assert rows[1].error["code"] == "interrupted"
    assert rows[1].execution_context is None


class _CloseFails(_FakeSession):
    async def __aexit__(self, *exc_info: object) -> None:
        raise RuntimeError("connection reset while closing")


@pytest.mark.asyncio
async def test_a_failed_session_close_after_a_run_does_not_queue_a_second_outcome():
    ready: asyncio.Queue[int] = asyncio.Queue()
    outcomes: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
    worker = asyncio.create_task(
        run_execution_worker(
            ready,
            outcomes,
            engine=_engine(),
            session_factory=lambda: _CloseFails({1: _execution(prompt="ok")}),
        )
    )
    try:
        await ready.put(1)
        await asyncio.wait_for(ready.join(), timeout=5)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    assert outcomes.qsize() == 1  # the real result only, not an extra internal_error
    assert outcomes.get_nowait().response.task_output == "OK"


@pytest.mark.asyncio
async def test_stop_logs_every_outcome_left_unsaved_after_the_drain_timeout(caplog):
    async def hang() -> None:
        await asyncio.Event().wait()  # the database never answers

    def hanging_factory():
        session = _FakeSession({1: _execution(1), 2: _execution(2)})
        session.commit = AsyncMock(side_effect=hang)
        return session

    outcomes: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
    workers = ExecutionWorkers(
        asyncio.Queue(),
        outcomes,
        engine=_engine(),
        session_factory=hanging_factory,
        execution_workers=0,
        drain_seconds=0.05,
    )
    workers.start()
    await outcomes.put(ExecutionOutcome(1, response=_response("in flight")))
    await outcomes.put(ExecutionOutcome(2, response=_response("still queued")))
    await asyncio.sleep(0.01)  # the outcome worker is stuck saving outcome 1

    with caplog.at_level(logging.ERROR):
        await workers.stop()

    lost = _lost_outcomes(caplog)
    assert lost[1].final_output == "in flight" and lost[1].reason == "cancelled at shutdown"
    assert lost[2].final_output == "still queued" and lost[2].reason == "shutdown drain timeout"
    assert outcomes.empty() and all(task.done() for task in workers.tasks)


def _lost_outcomes(caplog) -> dict[int, logging.LogRecord]:
    return {r.execution_id: r for r in caplog.records if "could not be saved" in r.getMessage()}


async def _wait_until(condition, attempts: int = 400) -> None:
    for _ in range(attempts):  # up to ~2s
        if condition():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("condition not met in time")


@pytest.mark.asyncio
async def test_a_cancelled_save_is_logged_before_the_session_closes(caplog):
    class _StuckSession(_FakeSession):
        async def __aexit__(self, *exc_info: object) -> None:
            await asyncio.Event().wait()  # closing waits on a database that never answers

    async def hang() -> None:
        await asyncio.Event().wait()

    def stuck_factory():
        session = _StuckSession(
            {1: _execution(status=ExecutionStatus.RUNNING)}, {1: _task(TaskStatus.IN_PROGRESS)}
        )
        session.commit = AsyncMock(side_effect=hang)
        return session

    outcomes: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
    worker = asyncio.create_task(
        run_outcome_worker(asyncio.Queue(), outcomes, session_factory=stuck_factory)
    )
    with caplog.at_level(logging.ERROR):
        await outcomes.put(ExecutionOutcome(1, response=_response("keep me")))
        await asyncio.sleep(0.01)  # stuck in the commit
        worker.cancel()
        # The outcome is in the log while the worker is still stuck closing the session.
        await _wait_until(lambda: 1 in _lost_outcomes(caplog))
        assert not worker.done()
    worker.cancel()
    await asyncio.gather(worker, return_exceptions=True)

    assert _lost_outcomes(caplog)[1].final_output == "keep me"


@pytest.mark.asyncio
async def test_a_save_cancelled_during_the_retry_wait_is_logged(caplog):
    def broken_factory():
        session = _FakeSession({1: _execution(status=ExecutionStatus.RUNNING)})
        session.commit = AsyncMock(side_effect=RuntimeError("database down"))
        return session

    outcomes: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
    worker = asyncio.create_task(
        run_outcome_worker(
            asyncio.Queue(), outcomes, session_factory=broken_factory, retry_delay=60
        )
    )
    with caplog.at_level(logging.ERROR):
        await outcomes.put(ExecutionOutcome(1, response=_response("retrying")))
        await asyncio.sleep(0.01)  # first attempt failed; waiting 60s before the next
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    lost = _lost_outcomes(caplog)
    assert lost[1].final_output == "retrying" and lost[1].reason == "cancelled at shutdown"
    assert len([r for r in caplog.records if "could not be saved" in r.getMessage()]) == 1


# ------------------------------------------------------------- shutdown (stop phases)
def _tasks(*task_ids: int, status: TaskStatus = TaskStatus.PENDING) -> dict[int, Task]:
    return {i: Task(id=i, user_id=7, name=f"t{i}", status=status.value) for i in task_ids}


def _workers(rows, tasks, *, engine=None, **options) -> ExecutionWorkers:
    return ExecutionWorkers(
        asyncio.Queue(),
        asyncio.Queue(),
        engine=engine or _engine(),
        session_factory=_factory(rows, tasks, []),
        **options,
    )


def _assert_cancelled_by_shutdown(execution: Execution, task: Task) -> None:
    assert execution.status is ExecutionStatus.CANCELLED
    assert execution.error["code"] == "interrupted"
    assert execution.completed_at is not None
    assert task.status == "cancelled"


@pytest.mark.asyncio
async def test_an_execution_cancelled_before_it_is_claimed_is_saved_as_cancelled():
    rows, tasks = {1: _execution(1)}, _tasks(1)
    workers = _workers(rows, tasks, execution_workers=0)  # nobody takes the id
    workers.start()
    await workers.ready_queue.put(1)

    await workers.stop()

    _assert_cancelled_by_shutdown(rows[1], tasks[1])
    assert rows[1].started_at is None  # never started
    assert workers.ready_queue.empty() and workers.outcome_queue.empty()


@pytest.mark.asyncio
async def test_an_execution_cancelled_while_being_claimed_is_saved_as_cancelled(monkeypatch):
    claiming = asyncio.Event()

    async def slow_claim(self, execution_id):
        claiming.set()
        await asyncio.Event().wait()  # the claim's round trip to the database

    monkeypatch.setattr(ExecutionRepository, "claim", slow_claim)
    rows, tasks = {1: _execution(1)}, _tasks(1)
    workers = _workers(rows, tasks, execution_workers=1, grace_seconds=0)
    workers.start()
    await workers.ready_queue.put(1)
    await asyncio.wait_for(claiming.wait(), timeout=2)

    await workers.stop()

    _assert_cancelled_by_shutdown(rows[1], tasks[1])
    assert all(task.done() for task in workers.tasks)


@pytest.mark.asyncio
async def test_an_execution_cancelled_during_the_model_call_is_saved_as_cancelled():
    rows, tasks = {1: _execution(1)}, _tasks(1)
    engine = _engine(block=asyncio.Event())  # the model call never returns
    workers = _workers(rows, tasks, engine=engine, execution_workers=1, grace_seconds=0)
    workers.start()
    await workers.ready_queue.put(1)
    await _wait_until(lambda: engine.execute.call_count == 1)

    await workers.stop()

    _assert_cancelled_by_shutdown(rows[1], tasks[1])
    assert rows[1].started_at is not None  # it had started
    assert rows[1].execution_context == {"execution_id": 1, "conversation_history": []}


@pytest.mark.asyncio
async def test_a_run_that_finishes_within_the_grace_period_is_saved_normally():
    release = asyncio.Event()
    rows, tasks = {1: _execution(1), 2: _execution(2, task_id=2)}, _tasks(1, 2)
    engine = _engine(block=release)
    workers = _workers(rows, tasks, engine=engine, execution_workers=1, grace_seconds=5)
    workers.start()
    await workers.ready_queue.put(1)
    await workers.ready_queue.put(2)
    await _wait_until(lambda: engine.execute.call_count == 1)  # 1 running, 2 queued

    stopping = asyncio.create_task(workers.stop())
    await asyncio.sleep(0.05)
    assert not stopping.done()  # waiting for run 1
    release.set()  # run 1 finishes inside the grace period
    await asyncio.wait_for(stopping, timeout=5)

    assert rows[1].status is ExecutionStatus.COMPLETED and rows[1].final_output == "HI"
    assert tasks[1].status == "completed"
    _assert_cancelled_by_shutdown(rows[2], tasks[2])  # queued: not started during shutdown
    assert rows[2].started_at is None and engine.execute.call_count == 1


@pytest.mark.asyncio
async def test_a_run_still_going_when_the_grace_period_ends_is_cancelled():
    rows, tasks = {1: _execution(1)}, _tasks(1)
    engine = _engine(block=asyncio.Event())
    workers = _workers(rows, tasks, engine=engine, execution_workers=1, grace_seconds=0.05)
    workers.start()
    await workers.ready_queue.put(1)
    await _wait_until(lambda: engine.execute.call_count == 1)

    await asyncio.wait_for(workers.stop(), timeout=5)

    _assert_cancelled_by_shutdown(rows[1], tasks[1])


@pytest.mark.asyncio
async def test_idle_workers_stop_at_once_without_waiting_for_the_grace_period():
    workers = _workers({}, {}, execution_workers=2, grace_seconds=60)
    workers.start()
    await asyncio.sleep(0.01)  # both workers are waiting on the empty ready queue

    await asyncio.wait_for(workers.stop(), timeout=1)

    assert all(task.done() for task in workers.tasks)


@pytest.mark.asyncio
async def test_stop_saves_pending_outcomes_within_the_drain_window(caplog):
    rows = {i: _execution(i, task_id=i, status=ExecutionStatus.RUNNING) for i in (1, 2, 3)}
    tasks = _tasks(1, 2, 3, status=TaskStatus.IN_PROGRESS)

    def factory():
        session = _FakeSession(rows, tasks)

        async def slow_commit() -> None:
            await asyncio.sleep(0.02)
            await session.apply_pending()

        session.commit = AsyncMock(side_effect=slow_commit)
        return session

    outcomes: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
    workers = ExecutionWorkers(
        asyncio.Queue(), outcomes, engine=_engine(), session_factory=factory,
        execution_workers=0, drain_seconds=5,
    )
    workers.start()
    for i in (1, 2, 3):
        outcomes.put_nowait(ExecutionOutcome(i, response=_response(f"answer {i}")))

    with caplog.at_level(logging.ERROR):
        await workers.stop()

    assert [rows[i].final_output for i in (1, 2, 3)] == ["answer 1", "answer 2", "answer 3"]
    assert all(tasks[i].status == "completed" for i in (1, 2, 3))
    assert _lost_outcomes(caplog) == {} and "left unsaved" not in caplog.text


@pytest.mark.asyncio
async def test_a_failed_session_creation_is_recorded_and_the_worker_keeps_going():
    rows, tasks = {1: _execution(1), 2: _execution(2, task_id=2)}, _tasks(1, 2)
    created: list[int] = []

    def factory():
        created.append(1)
        if len(created) == 1:
            raise OperationalError("connect", {}, ConnectionRefusedError())
        return _FakeSession(rows, tasks)

    ready: asyncio.Queue[int] = asyncio.Queue()
    outcomes: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
    worker = asyncio.create_task(
        run_execution_worker(ready, outcomes, engine=_engine(), session_factory=factory)
    )
    try:
        await ready.put(1)
        await ready.put(2)
        await asyncio.wait_for(ready.join(), timeout=5)
        assert not worker.done()  # still serving the queue
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    first, second = outcomes.get_nowait(), outcomes.get_nowait()
    assert (first.execution_id, first.error.code) == (1, "internal_error")
    assert second.execution_id == 2 and second.response.task_output == "HI"
    # Saved, the failure does not leave execution 1 stuck as "created".
    await _service(_FakeSession(rows, tasks)).save_outcome(first)
    assert rows[1].status is ExecutionStatus.FAILED and tasks[1].status == "failed"


@pytest.mark.asyncio
async def test_a_failed_session_close_after_a_save_is_retried_harmlessly(caplog):
    rows = {1: _execution(status=ExecutionStatus.RUNNING)}
    tasks = {1: _task(TaskStatus.IN_PROGRESS)}
    sessions: list[_FakeSession] = []

    def factory():
        # The first save commits, then closing its session fails: the save is retried.
        session = (_CloseFails if not sessions else _FakeSession)(rows, tasks)
        sessions.append(session)
        return session

    outcomes: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
    worker = asyncio.create_task(
        run_outcome_worker(asyncio.Queue(), outcomes, session_factory=factory, retry_delay=0)
    )
    try:
        with caplog.at_level(logging.INFO):
            await outcomes.put(ExecutionOutcome(1, response=_response("saved once")))
            await asyncio.wait_for(outcomes.join(), timeout=5)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    assert len(sessions) == 2  # one save, one harmless retry
    sessions[0].commit.assert_awaited_once()
    sessions[1].commit.assert_not_awaited()  # nothing left to write
    assert rows[1].status is ExecutionStatus.COMPLETED and rows[1].final_output == "saved once"
    assert tasks[1].status == "completed"
    assert "already finished" in caplog.text
    assert "unexpected task status transition" not in caplog.text
    assert _lost_outcomes(caplog) == {}
