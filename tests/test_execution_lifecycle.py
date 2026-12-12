"""ExecutionRepository lifecycle methods, without a database (the session is a mock)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

import app.models  # noqa: F401 - configures every mapper the Execution relationships need
from app.models.enums import ExecutionStatus
from app.models.execution import Execution
from app.repositories.exceptions import ExecutionAlreadyFinishedError
from app.repositories.execution import ExecutionRepository
from app.schemas.execution import ExecutionContext, ExecutionError


def _repository() -> ExecutionRepository:
    session = MagicMock()
    session.flush = AsyncMock()
    return ExecutionRepository(session)


def _execution() -> Execution:
    return Execution(task_id=1, agent_id=None, agent_config={}, status=ExecutionStatus.CREATED)


def _finishing(execution: Execution) -> ExecutionRepository:
    """A repository whose atomic UPDATE (tested against PostgreSQL) applies to ``execution``."""
    repository = _repository()

    async def update_if_active(execution_id: int, changes: dict) -> Execution:
        for key, value in changes.items():
            setattr(execution, key, value)
        return execution

    repository._update_if_active = AsyncMock(side_effect=update_if_active)
    return repository


@pytest.mark.asyncio
async def test_running_stamps_started_at_once_and_clears_completed_at():
    repository, execution = _repository(), _execution()

    await repository.update_status(execution, ExecutionStatus.RUNNING)
    first_start = execution.started_at
    await repository.update_status(execution, ExecutionStatus.RUNNING)

    assert execution.status is ExecutionStatus.RUNNING
    assert first_start is not None and execution.started_at == first_start
    assert execution.completed_at is None
    repository.session.flush.assert_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status", [ExecutionStatus.COMPLETED, ExecutionStatus.FAILED, ExecutionStatus.CANCELLED]
)
async def test_terminal_statuses_stamp_completed_at(status):
    repository, execution = _repository(), _execution()
    await repository.update_status(execution, ExecutionStatus.RUNNING)

    await repository.update_status(execution, status)

    assert execution.status is status
    assert execution.completed_at is not None
    assert execution.completed_at >= execution.started_at


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status", [ExecutionStatus.COMPLETED, ExecutionStatus.FAILED, ExecutionStatus.CANCELLED]
)
async def test_a_finished_execution_cannot_change_status(status):
    repository, execution = _repository(), _execution()
    await repository.update_status(execution, status)

    for target in ExecutionStatus:
        with pytest.raises(ExecutionAlreadyFinishedError):
            await repository.update_status(execution, target)
    assert execution.status is status


@pytest.mark.asyncio
async def test_save_result_stores_output_and_context_and_clears_error():
    execution = _execution()
    repository = _finishing(execution)
    execution.error = {"code": "old"}
    context = ExecutionContext(execution_id=7)

    await repository.save_result(7, "final answer", context)

    assert execution.status is ExecutionStatus.COMPLETED
    assert execution.final_output == "final answer"
    assert execution.error is None
    assert execution.execution_context == {"execution_id": 7, "conversation_history": []}
    assert execution.completed_at is not None


@pytest.mark.asyncio
async def test_save_failure_stores_structured_error_and_clears_output():
    execution = _execution()
    repository = _finishing(execution)
    execution.final_output = "stale"
    error = ExecutionError(code="provider_rate_limited", message="Try again later.", retryable=True)

    await repository.save_failure(7, error)

    assert execution.status is ExecutionStatus.FAILED
    assert execution.final_output is None
    assert execution.error == {
        "code": "provider_rate_limited",
        "message": "Try again later.",
        "error_type": None,
        "retryable": True,
        "details": None,
    }
    assert execution.completed_at is not None
