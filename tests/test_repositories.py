import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ExecutionStatus
from app.repositories.agent import AgentRepository
from app.repositories.exceptions import ExecutionAlreadyFinishedError
from app.repositories.execution import ExecutionRepository
from app.repositories.task import TaskRepository
from app.repositories.token import TokenRepository
from app.repositories.user import UserRepository
from app.schemas.execution import Conversation, ExecutionContext, ExecutionError
from app.schemas.providers import ModelResponse


async def _user(repo: UserRepository, email: str):
    return await repo.create(email=email, hashed_password="h", full_name=None)


async def test_user_repository(db_session: AsyncSession):
    repo = UserRepository(db_session)
    user = await _user(repo, "a@example.com")
    assert (await repo.get(user.id)).email == "a@example.com"
    assert (await repo.get_by_email("a@example.com")).id == user.id
    assert await repo.get_by_email("nobody@example.com") is None
    assert await repo.get(99999) is None

    await repo.update(user, {"full_name": "Ann"})
    assert (await repo.get_by_email("a@example.com")).full_name == "Ann"
    await repo.delete(user)
    assert await repo.get(user.id) is None


async def test_agent_repository_scoping_and_paging(db_session: AsyncSession):
    users, agents = UserRepository(db_session), AgentRepository(db_session)
    u1, u2 = await _user(users, "1@example.com"), await _user(users, "2@example.com")
    for i in range(4):
        await agents.create(user_id=u1.id, values={"name": f"a{i}", "provider": "p", "model": "m"})
    await agents.create(user_id=u2.id, values={"name": "other", "provider": "p", "model": "m"})

    assert await agents.count_for_user(u1.id) == 4
    page = await agents.list_for_user(u1.id, limit=3, offset=1)
    assert [a.name for a in page] == ["a2", "a1", "a0"]
    assert {a.user_id for a in page} == {u1.id}


async def test_task_repository_filters(db_session: AsyncSession):
    users, agents, tasks = (
        UserRepository(db_session),
        AgentRepository(db_session),
        TaskRepository(db_session),
    )
    user = await _user(users, "1@example.com")
    agent = await agents.create(
        user_id=user.id, values={"name": "a", "provider": "p", "model": "m"}
    )
    await tasks.create(
        user_id=user.id, values={"name": "t1", "status": "pending", "agent_id": agent.id}
    )
    await tasks.create(
        user_id=user.id, values={"name": "t2", "status": "completed", "agent_id": agent.id}
    )
    await tasks.create(user_id=user.id, values={"name": "t3", "status": "completed"})

    assert await tasks.count_for_user(user.id) == 3
    assert await tasks.count_for_user(user.id, status="completed") == 2
    assert await tasks.count_for_user(user.id, agent_id=agent.id) == 2
    assert await tasks.count_for_user(user.id, agent_id=agent.id, status="completed") == 1
    listed = await tasks.list_for_user(user.id, limit=10, offset=0, status="completed")
    assert [t.name for t in listed] == ["t3", "t2"]
    assert await tasks.count_for_user(user.id + 1) == 0


async def test_token_repository(db_session: AsyncSession):
    repo = TokenRepository(db_session)
    now = datetime.now(UTC)
    await repo.revoke("live", now + timedelta(hours=1))
    await repo.revoke("live", now + timedelta(hours=1))  # idempotent
    await repo.revoke("stale", now - timedelta(hours=1))
    assert await repo.is_revoked("live") and await repo.is_revoked("stale")
    assert not await repo.is_revoked("never-revoked")

    assert await repo.purge_expired(now) == 1
    assert await repo.is_revoked("live") and not await repo.is_revoked("stale")


async def test_execution_repository(db_session: AsyncSession):
    users, agents, tasks, executions = (
        UserRepository(db_session),
        AgentRepository(db_session),
        TaskRepository(db_session),
        ExecutionRepository(db_session),
    )
    user = await _user(users, "exec@example.com")
    agent = await agents.create(
        user_id=user.id,
        values={
            "name": "a",
            "description": "desc",
            "provider": "anthropic",
            "model": "claude-sonnet-4-6",
            "system_prompt": "Be helpful.",
            "config": {"max_tokens": 512},
        },
    )
    task = await tasks.create(user_id=user.id, values={"name": "run", "agent_id": agent.id})

    e1 = await executions.create_for_agent(task.id, agent, input_prompt="Summarize Q3.")
    # has_active_execution: true only for the task's own user while one is created/running.
    assert await executions.has_active_execution(task.id, user.id) is True  # e1 created
    assert await executions.has_active_execution(task.id, user.id + 1) is False
    await executions.update_status(e1, ExecutionStatus.RUNNING)
    assert await executions.has_active_execution(task.id, user.id) is True  # e1 running
    await executions.update_status(e1, ExecutionStatus.COMPLETED)
    assert await executions.has_active_execution(task.id, user.id) is False  # all finished

    # Once e1 has finished, the task may run again.
    e2 = await executions.create_execution(
        task.id,
        None,
        {
            "name": "snapshot-only",
            "provider": "openai",
            "model": "gpt-4o",
            "config": {"temperature": 0.2, "max_tokens": 1024},
        },
        input_prompt="Second run.",
    )
    fetched = await executions.get_execution(e1.execution_id)
    assert fetched is not None
    assert fetched.agent_id == agent.id
    assert fetched.input_prompt == "Summarize Q3."
    assert fetched.agent_config == {
        "name": "a",
        "description": "desc",
        "provider": "anthropic",
        "model": "claude-sonnet-4-6",
        "system_prompt": "Be helpful.",
        "config": {"max_tokens": 512},
    }
    assert await executions.get_execution(99999) is None
    listed = await executions.get_executions(task.id)
    assert [e.execution_id for e in listed] == [e1.execution_id, e2.execution_id]
    empty = await tasks.create(user_id=user.id, values={"name": "never run"})
    assert await executions.has_active_execution(empty.id, user.id) is False


async def test_the_database_allows_one_active_execution_per_task(db_session: AsyncSession):
    executions, first = await _new_execution(db_session)
    snapshot = {"name": "a", "provider": "openai", "model": "gpt-4o"}

    async with db_session.begin_nested():  # savepoint: the failed INSERT is rolled back alone
        with pytest.raises(IntegrityError, match="uq_executions_one_active_per_task"):
            await executions.create_execution(first.task_id, None, snapshot, input_prompt="2nd")

    await executions.update_status(first, ExecutionStatus.FAILED)
    second = await executions.create_execution(first.task_id, None, snapshot, input_prompt="retry")
    assert second.execution_id != first.execution_id


async def test_claim_is_atomic(db_session: AsyncSession):
    executions, execution = await _new_execution(db_session)
    await db_session.commit()

    claimed = await executions.claim(execution.execution_id)
    assert claimed is not None and claimed.status == ExecutionStatus.RUNNING
    assert claimed.started_at is not None
    # A second claim (e.g. a duplicate queue entry) gets nothing: the row is not 'created'.
    assert await executions.claim(execution.execution_id) is None
    assert await executions.claim(99999) is None


async def test_an_execution_is_finished_only_once(db_session: AsyncSession):
    executions, execution = await _new_execution(db_session)
    reason = ExecutionError(code="interrupted", message="Stopped.")

    finished = await executions.save_result(execution.execution_id, "the answer")
    assert finished is not None and finished.status == ExecutionStatus.COMPLETED
    # Later outcomes for the same execution change nothing.
    assert await executions.save_failure(execution.execution_id, reason) is None
    assert await executions.save_cancellation(execution.execution_id, reason) is None
    assert await executions.save_result(execution.execution_id, "again") is None
    assert await executions.save_result(99999, "missing") is None
    with pytest.raises(ExecutionAlreadyFinishedError):
        await executions.update_status(execution, ExecutionStatus.RUNNING)
    await db_session.commit()
    await db_session.refresh(execution)

    assert execution.status == ExecutionStatus.COMPLETED
    assert execution.final_output == "the answer" and execution.error is None


async def test_a_cancelled_execution_records_why(db_session: AsyncSession):
    executions, execution = await _new_execution(db_session)
    reason = ExecutionError(code="interrupted", message="The server stopped.")

    await executions.save_cancellation(execution.execution_id, reason)
    await db_session.commit()
    await db_session.refresh(execution)

    assert execution.status == ExecutionStatus.CANCELLED
    assert execution.error == reason.model_dump(mode="json")
    assert execution.final_output is None
    assert execution.started_at is None and execution.completed_at is not None


async def _committed_execution_id(session_factory) -> int:
    async with session_factory() as session:
        _, execution = await _new_execution(session)
        await session.commit()
        return execution.execution_id


async def test_concurrent_claims_in_independent_sessions_run_an_execution_once(session_factory):
    execution_id = await _committed_execution_id(session_factory)

    async def claim() -> bool:
        async with session_factory() as session:  # its own connection (NullPool)
            claimed = await ExecutionRepository(session).claim(execution_id)
            await session.commit()
            return claimed is not None

    results = await asyncio.gather(*(claim() for _ in range(5)))

    assert results.count(True) == 1


async def test_a_claim_waits_for_an_uncommitted_claim_and_then_gets_nothing(session_factory):
    execution_id = await _committed_execution_id(session_factory)

    async with session_factory() as first, session_factory() as second:
        assert await ExecutionRepository(first).claim(execution_id) is not None
        # The first claim holds the row lock until it commits: the second one waits for it ...
        contender = asyncio.create_task(ExecutionRepository(second).claim(execution_id))
        await asyncio.sleep(0.3)
        assert not contender.done()
        await first.commit()
        # ... then re-checks status = 'created' against the committed row, and gets nothing.
        assert await asyncio.wait_for(contender, timeout=5) is None


async def test_racing_outcomes_in_independent_sessions_finish_an_execution_once(session_factory):
    execution_id = await _committed_execution_id(session_factory)
    reason = ExecutionError(code="interrupted", message="Stopped.")

    async with session_factory() as first, session_factory() as second:
        assert await ExecutionRepository(first).save_result(execution_id, "real result")
        contender = asyncio.create_task(
            ExecutionRepository(second).save_cancellation(execution_id, reason)
        )
        await asyncio.sleep(0.3)
        assert not contender.done()  # waiting on the row lock
        await first.commit()
        assert await asyncio.wait_for(contender, timeout=5) is None
        await second.commit()

    async with session_factory() as check:
        execution = await ExecutionRepository(check).get_execution(execution_id)
    assert execution.status == ExecutionStatus.COMPLETED
    assert execution.final_output == "real result" and execution.error is None


async def test_save_result_stores_usage_metadata(db_session: AsyncSession):
    executions, execution = await _new_execution(db_session)
    response = ModelResponse(
        model_name="gpt-4o-2024-08-06",
        task_output="done",
        input_tokens=120,
        output_tokens=45,
        stop_reason="end_turn",
        provider_request_id="req_42",
    )

    await executions.save_result(execution.execution_id, "done", response=response)
    await db_session.commit()
    await db_session.refresh(execution)

    assert (execution.input_tokens, execution.output_tokens) == (120, 45)
    assert execution.stop_reason == "end_turn"
    assert execution.response_model == "gpt-4o-2024-08-06"
    assert execution.provider_request_id == "req_42"


async def _new_execution(db_session: AsyncSession):
    users, tasks, executions = (
        UserRepository(db_session),
        TaskRepository(db_session),
        ExecutionRepository(db_session),
    )
    user = await _user(users, "lifecycle@example.com")
    task = await tasks.create(user_id=user.id, values={"name": "run"})
    execution = await executions.create_execution(
        task.id, None, {"name": "a", "provider": "openai", "model": "gpt-4o"}, input_prompt="q"
    )
    return executions, execution


async def test_execution_starts_empty_and_records_a_result(db_session: AsyncSession):
    executions, execution = await _new_execution(db_session)
    await db_session.refresh(execution)
    assert execution.status == ExecutionStatus.CREATED
    assert execution.final_output is None and execution.error is None
    assert execution.started_at is None and execution.completed_at is None

    await executions.update_status(execution, ExecutionStatus.RUNNING)
    started_at = execution.started_at
    assert started_at is not None and execution.completed_at is None
    await executions.update_status(execution, ExecutionStatus.RUNNING)
    assert execution.started_at == started_at  # first start is kept

    context = ExecutionContext(
        execution_id=execution.execution_id,
        conversation_history=[Conversation(input_prompt="q", output_prompt="answer")],
    )
    await executions.save_result(execution.execution_id, "answer", context)
    await db_session.commit()
    await db_session.refresh(execution)

    assert execution.status == ExecutionStatus.COMPLETED
    assert execution.final_output == "answer"
    assert execution.error is None
    assert execution.execution_context == context.model_dump(mode="json")
    assert execution.started_at == started_at
    assert execution.completed_at is not None and execution.completed_at >= started_at


async def test_execution_records_a_structured_failure(db_session: AsyncSession):
    executions, execution = await _new_execution(db_session)
    await executions.update_status(execution, ExecutionStatus.RUNNING)
    error = ExecutionError(
        code="output_truncated",
        message="The response was cut off at the max_tokens limit.",
        error_type="OutputTruncatedError",
        retryable=False,
        details={"provider": "openai", "stop_reason": "max_tokens"},
    )

    await executions.save_failure(execution.execution_id, error)
    await db_session.commit()
    await db_session.refresh(execution)

    assert execution.status == ExecutionStatus.FAILED
    assert execution.error == error.model_dump(mode="json")
    assert execution.final_output is None
    assert execution.completed_at is not None and execution.completed_at >= execution.started_at
