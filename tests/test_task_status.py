"""A task's status only moves in order (real PostgreSQL).

Clients cannot set a task's status (see test_executions); only executions move it, through
``TaskService.record_execution_status``. Every (task status, execution event) pair is tried
here: an in-order move is saved, an out-of-order one is skipped and logged, never saved.
"""

from __future__ import annotations

import logging

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.enums import ExecutionStatus, TaskStatus
from app.models.task import Task
from app.services.task import TaskService
from tests.conftest import create_task, set_task_status

SKIPPED = "unexpected task status transition skipped"

# (task status before, execution event) -> task status after. Any pair not listed is out of
# order and must leave the task as it was. Written out here, not imported from the service,
# so that changing the rules takes a deliberate change in both places.
IN_ORDER: dict[tuple[str, ExecutionStatus], str] = {
    ("pending", ExecutionStatus.CREATED): "pending",  # queued
    ("pending", ExecutionStatus.RUNNING): "in_progress",  # picked up by a worker
    ("pending", ExecutionStatus.FAILED): "failed",  # failed before it started
    ("pending", ExecutionStatus.CANCELLED): "cancelled",  # interrupted while queued
    ("in_progress", ExecutionStatus.COMPLETED): "completed",
    ("in_progress", ExecutionStatus.FAILED): "failed",
    ("in_progress", ExecutionStatus.CANCELLED): "cancelled",
    ("completed", ExecutionStatus.CREATED): "pending",  # run again
    ("failed", ExecutionStatus.CREATED): "pending",
    ("cancelled", ExecutionStatus.CREATED): "pending",
}


async def _record(
    session_factory: async_sessionmaker[AsyncSession], task_id: int, event: ExecutionStatus
) -> str:
    """Record one execution event the way the pipeline does, then read the saved status."""
    async with session_factory() as session:
        await TaskService(session).record_execution_status(task_id, event)
        await session.commit()
    async with session_factory() as session:
        task = await session.get(Task, task_id)
        assert task is not None
        return task.status


@pytest.mark.parametrize("event", list(ExecutionStatus), ids=lambda e: f"{e.value}-event")
@pytest.mark.parametrize("before", list(TaskStatus), ids=lambda s: f"task-{s.value}")
async def test_task_status_moves_only_in_order(
    client: AsyncClient,
    alice,
    session_factory: async_sessionmaker[AsyncSession],
    caplog: pytest.LogCaptureFixture,
    before: TaskStatus,
    event: ExecutionStatus,
):
    task = await create_task(client, alice)
    await set_task_status(session_factory, task["id"], before.value)

    with caplog.at_level(logging.ERROR, logger="app.services.task"):
        after = await _record(session_factory, task["id"], event)

    expected = IN_ORDER.get((before.value, event))
    if expected is None:  # out of order: refused, and the task is unchanged
        assert after == before.value
        assert SKIPPED in caplog.text
    else:
        assert after == expected
        assert SKIPPED not in caplog.text


async def test_late_events_from_an_earlier_run_do_not_move_the_task(
    client: AsyncClient,
    alice,
    session_factory: async_sessionmaker[AsyncSession],
    caplog: pytest.LogCaptureFixture,
):
    """Events in the order they arrive: run 1 finishes, run 2 is queued, then stale ones."""
    task = await create_task(client, alice)
    steps = [
        (ExecutionStatus.CREATED, "pending"),  # run 1 queued
        (ExecutionStatus.RUNNING, "in_progress"),  # run 1 started
        (ExecutionStatus.COMPLETED, "completed"),  # run 1 finished
        (ExecutionStatus.RUNNING, "completed"),  # stale "started" of run 1: refused
        (ExecutionStatus.CREATED, "pending"),  # run 2 queued
        (ExecutionStatus.COMPLETED, "pending"),  # stale "finished" of run 1: refused
        (ExecutionStatus.RUNNING, "in_progress"),  # run 2 started
        (ExecutionStatus.CREATED, "in_progress"),  # stale "queued": refused
        (ExecutionStatus.FAILED, "failed"),  # run 2 failed
    ]

    with caplog.at_level(logging.ERROR, logger="app.services.task"):
        seen = [await _record(session_factory, task["id"], event) for event, _ in steps]

    assert seen == [expected for _, expected in steps]
    assert caplog.text.count(SKIPPED) == 3
