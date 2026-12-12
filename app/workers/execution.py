"""Background workers for the execution pipeline.

They run independently of HTTP requests, started and stopped by the app lifespan::

    ready_queue   --(execution workers x N)-->  outcome_queue  --(outcome worker x 1)-->  PostgreSQL

* Execution workers take an execution id, open their **own** session from the application's
  async session factory, and run it with the one ``ExecutionEngine`` built at startup.
* The outcome worker saves every outcome - success or failure - in a fresh session per attempt,
  retrying with backoff. While the database is unreachable it keeps retrying until shutdown;
  other errors get a few attempts. An outcome that still cannot be saved is logged in full at
  ERROR level, never silently dropped, and the execution is then finished with a minimal
  ``outcome_not_saved`` failure, so it does not stay active and block its task.
* ``stop()`` shuts down in phases: (1) no new work is taken; (2) runs in progress get a grace
  period to finish, then are interrupted; (3) ids still waiting in the ready queue are
  cancelled; (4) the outcome worker saves what is left, bounded by a timeout; (5) any outcome
  still unsaved then - the one being saved and those still queued - is logged in full.
  Interrupted and never-started executions are saved as ``cancelled`` with the error code
  ``interrupted``.

The queues are in-memory, so this only covers a clean shutdown. After a crash, executions left
``created`` or ``running`` are cancelled (error code ``interrupted``) at the next startup, by
``ExecutionService.recover_interrupted``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.baseengine import BaseEngine
from app.integrations.chatgpt_oauth import ChatGPTOAuthClient
from app.services.execution import (
    ExecutionOutcome,
    ExecutionService,
    ModelCatalogCache,
    execution_error_from,
)

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], AsyncSession]

EXECUTION_WORKER_COUNT = 2  # executions run concurrently (different tasks)
# Saving an outcome is retried, then the outcome is logged in full as a last resort.
SAVE_ATTEMPTS = 3  # other errors (a bug or bad data won't fix itself)
SAVE_TRANSIENT_ATTEMPTS: int | None = None  # database unreachable: retry until shutdown
SAVE_RETRY_DELAY_SECONDS = 1.0  # doubled after each failed attempt ...
SAVE_RETRY_MAX_DELAY_SECONDS = 30.0  # ... up to this
_MAX_BACKOFF_EXPONENT = 16  # 2**16 s is far beyond the cap; larger only risks float overflow
# Errors that mean "the database is unreachable or overloaded right now": retried until it is
# back. PoolTimeoutError is SQLAlchemy's pool checkout timeout (not a builtin TimeoutError).
_TRANSIENT_SAVE_ERRORS = (
    OperationalError,
    InterfaceError,
    PoolTimeoutError,
    ConnectionError,
    TimeoutError,
    OSError,
)
# SQLSTATE classes with the same meaning: 08 connection exception, 53 insufficient resources
# (e.g. 53300 too many connections), 57P operator intervention (e.g. 57P03 starting up).
# asyncpg reports these as a plain DBAPIError, so they are recognised by code.
_TRANSIENT_SQLSTATE_PREFIXES = ("08", "53", "57P")
SHUTDOWN_GRACE_SECONDS = 20.0  # how long shutdown lets runs in progress finish
SHUTDOWN_DRAIN_SECONDS = 10.0  # how long shutdown waits for outcomes to be saved


@dataclass
class WorkerControl:
    """Shared by ``ExecutionWorkers.stop()`` and the execution workers.

    ``stopping``: once set, a worker finishes its current run but takes no new one.
    ``busy``: the worker tasks that are running an execution right now (the others are idle,
    waiting on the ready queue, and can be stopped at once).
    """

    stopping: asyncio.Event = field(default_factory=asyncio.Event)
    busy: set[asyncio.Task[Any]] = field(default_factory=set)


async def run_execution_worker(
    ready_queue: asyncio.Queue[int],
    outcome_queue: asyncio.Queue[ExecutionOutcome],
    *,
    engine: BaseEngine,
    session_factory: SessionFactory,
    time_limit: float | None = None,
    control: WorkerControl | None = None,
    model_catalog: ModelCatalogCache | None = None,
    chatgpt_oauth: ChatGPTOAuthClient | None = None,
) -> None:
    """Take execution ids off the ready queue and run each in its own session, until stopped.

    Once ``run_execution`` is entered it queues exactly one outcome on every path (including
    cancellation), so the worker queues one itself only if it never got that far. Queueing
    another after that - e.g. when closing the session fails after a successful run - would
    overwrite the real result.
    """
    control = control if control is not None else WorkerControl()
    me = asyncio.current_task()
    while not control.stopping.is_set():
        execution_id = await ready_queue.get()
        if me is not None:
            control.busy.add(me)
        service_started = False

        try:
            async with session_factory() as session:
                service = ExecutionService(
                    session,
                    ready_queue,
                    outcome_queue,
                    model_catalog=model_catalog,
                    chatgpt_oauth=chatgpt_oauth,
                )

                service_started = True
                await service.run_execution(execution_id, engine, time_limit=time_limit)

        except asyncio.CancelledError:
            if not service_started:
                outcome_queue.put_nowait(ExecutionOutcome.interrupted(execution_id))
            raise

        except Exception as exc:
            logger.exception("Execution worker error", extra={"execution_id": execution_id})
            if not service_started:
                outcome_queue.put_nowait(
                    ExecutionOutcome(execution_id, error=execution_error_from(exc))
                )

        finally:
            if me is not None:
                control.busy.discard(me)
            ready_queue.task_done()


def log_unsaved_outcome(outcome: ExecutionOutcome, reason: str) -> None:
    """Last resort: write the whole outcome to the log, which is now its only copy."""
    logger.error(
        "execution outcome could not be saved; logged here instead",
        extra={
            "execution_id": outcome.execution_id,
            "reason": reason,
            "final_output": outcome.response.task_output if outcome.response else None,
            "error": outcome.error.model_dump(mode="json") if outcome.error else None,
            "execution_context": (
                outcome.context.model_dump(mode="json") if outcome.context else None
            ),
        },
    )


def backoff_delay(attempt: int, retry_delay: float, max_retry_delay: float) -> float:
    """``retry_delay`` doubled per failed attempt, capped at ``max_retry_delay``.

    The exponent is capped before the power is taken: saves of transient errors are retried
    without limit, and ``2 ** attempt`` as a float overflows after about 1025 attempts.
    """
    return min(retry_delay * 2 ** min(attempt - 1, _MAX_BACKOFF_EXPONENT), max_retry_delay)


def _is_client_side_value_error(exc: DBAPIError) -> bool:
    """Whether the driver refused a value before sending it (e.g. an int out of range).

    asyncpg raises such errors as ``DataError``, a subclass of its ``InterfaceError`` and of
    ``ValueError``; SQLAlchemy's dialect then reports them as ``InterfaceError``, which would
    otherwise look like a lost connection. The same value fails on every retry.
    """
    seen: BaseException | None = exc.orig
    for _ in range(3):  # the dialect's error, then the driver's error it was raised from
        if seen is None:
            return False
        if isinstance(seen, ValueError):
            return True
        seen = seen.__cause__
    return False


def is_transient_save_error(exc: BaseException) -> bool:
    """Whether a failed save is worth retrying until it works: the database was unreachable."""
    if isinstance(exc, DBAPIError):
        if exc.connection_invalidated:
            return True
        if _is_client_side_value_error(exc):
            return False
        sqlstate = getattr(exc.orig, "sqlstate", None)
        if isinstance(sqlstate, str) and sqlstate.startswith(_TRANSIENT_SQLSTATE_PREFIXES):
            return True
    return isinstance(exc, _TRANSIENT_SAVE_ERRORS)


async def save_with_retry(
    outcome: ExecutionOutcome,
    ready_queue: asyncio.Queue[int],
    outcome_queue: asyncio.Queue[ExecutionOutcome],
    *,
    session_factory: SessionFactory,
    attempts: int = SAVE_ATTEMPTS,
    transient_attempts: int | None = SAVE_TRANSIENT_ATTEMPTS,
    retry_delay: float = SAVE_RETRY_DELAY_SECONDS,
    max_retry_delay: float = SAVE_RETRY_MAX_DELAY_SECONDS,
    fallback: bool = True,
) -> bool:
    """Save one outcome, retrying in a fresh session each time. ``False`` if it was not saved.

    Transient failures (database unreachable) and other failures are counted separately, so
    one kind never uses up the attempts meant for the other. ``transient_attempts=None``
    retries transient errors until shutdown cancels the save.

    When the outcome is given up on, it is logged in full; then, with ``fallback``, a minimal
    stand-in (``ExecutionOutcome.without_payload``) is saved, so the execution still finishes
    and does not block its task until the next restart.

    If shutdown cancels the save (mid-save, while the session closes, or during a retry wait)
    and the outcome is not known to be saved, it is logged in full before the cancellation
    goes on. If the cancel hit the commit itself, the row may or may not have been written;
    it is logged to be safe.
    """
    logged = False

    def log_once(reason: str) -> None:
        nonlocal logged
        if not logged:
            logged = True
            log_unsaved_outcome(outcome, reason=reason)

    attempt = 0
    transient_failures = 0
    other_failures = 0
    while True:
        attempt += 1
        saved = False
        try:
            async with session_factory() as session:
                try:
                    service = ExecutionService(session, ready_queue, outcome_queue)
                    await service.save_outcome(outcome)
                    saved = True
                except asyncio.CancelledError:
                    # Log *before* the session closes: closing waits on the database, which
                    # may be exactly what is stuck.
                    log_once("cancelled at shutdown")
                    raise
            return True
        except asyncio.CancelledError:
            # Cancelled while the session was closing, after a failed save.
            if not saved:
                log_once("cancelled at shutdown")
            raise
        except Exception as exc:
            transient = is_transient_save_error(exc)
            if transient:
                transient_failures += 1
            else:
                other_failures += 1
            logger.warning(
                "saving execution outcome failed",
                exc_info=True,
                extra={
                    "execution_id": outcome.execution_id,
                    "attempt": attempt,
                    "transient": transient,
                },
            )
            if other_failures >= attempts or (
                transient_attempts is not None and transient_failures >= transient_attempts
            ):
                break
            # A cancel here is raised inside this handler, so the CancelledError clause above
            # does not see it: catch it here.
            try:
                await asyncio.sleep(backoff_delay(attempt, retry_delay, max_retry_delay))
            except asyncio.CancelledError:
                log_once("cancelled at shutdown")
                raise
    log_once(f"save failed {attempt} times")
    if fallback:
        stand_in = outcome.without_payload()
        if await save_with_retry(
            stand_in,
            ready_queue,
            outcome_queue,
            session_factory=session_factory,
            attempts=attempts,
            transient_attempts=transient_attempts,
            retry_delay=retry_delay,
            max_retry_delay=max_retry_delay,
            fallback=False,
        ):
            logger.warning(
                "execution finished without its result, which could not be saved",
                extra={"execution_id": outcome.execution_id},
            )
    return False


async def run_outcome_worker(
    ready_queue: asyncio.Queue[int],
    outcome_queue: asyncio.Queue[ExecutionOutcome],
    *,
    session_factory: SessionFactory,
    attempts: int = SAVE_ATTEMPTS,
    transient_attempts: int | None = SAVE_TRANSIENT_ATTEMPTS,
    retry_delay: float = SAVE_RETRY_DELAY_SECONDS,
    max_retry_delay: float = SAVE_RETRY_MAX_DELAY_SECONDS,
) -> None:
    """Forever: take an outcome (success or failure) off the outcome queue and save it."""
    while True:
        outcome = await outcome_queue.get()
        try:
            await save_with_retry(
                outcome,
                ready_queue,
                outcome_queue,
                session_factory=session_factory,
                attempts=attempts,
                transient_attempts=transient_attempts,
                retry_delay=retry_delay,
                max_retry_delay=max_retry_delay,
            )
        except Exception:  # noqa: BLE001 - one outcome must never stop the only outcome worker
            # save_with_retry handles save errors itself; anything reaching here is a bug in
            # it. Keep the outcome (the log is now its only copy) and go on with the next one.
            logger.exception(
                "outcome worker error", extra={"execution_id": outcome.execution_id}
            )
            log_unsaved_outcome(outcome, reason="outcome worker error")
        finally:
            outcome_queue.task_done()


class ExecutionWorkers:
    """Owns the worker tasks: keeps references to them and stops them gracefully."""

    def __init__(
        self,
        ready_queue: asyncio.Queue[int],
        outcome_queue: asyncio.Queue[ExecutionOutcome],
        *,
        engine: BaseEngine,
        session_factory: SessionFactory,
        execution_workers: int = EXECUTION_WORKER_COUNT,
        save_attempts: int = SAVE_ATTEMPTS,
        save_transient_attempts: int | None = SAVE_TRANSIENT_ATTEMPTS,
        save_retry_delay: float = SAVE_RETRY_DELAY_SECONDS,
        save_max_retry_delay: float = SAVE_RETRY_MAX_DELAY_SECONDS,
        grace_seconds: float = SHUTDOWN_GRACE_SECONDS,
        drain_seconds: float = SHUTDOWN_DRAIN_SECONDS,
        time_limit: float | None = None,
        model_catalog: ModelCatalogCache | None = None,
        chatgpt_oauth: ChatGPTOAuthClient | None = None,
    ) -> None:
        self.ready_queue = ready_queue
        self.outcome_queue = outcome_queue
        self.engine = engine
        self.session_factory = session_factory
        self.execution_worker_count = execution_workers
        self.save_attempts = save_attempts
        self.save_transient_attempts = save_transient_attempts
        self.save_retry_delay = save_retry_delay
        self.save_max_retry_delay = save_max_retry_delay
        self.grace_seconds = grace_seconds  # 0 = interrupt runs in progress at once
        self.drain_seconds = drain_seconds
        self.time_limit = time_limit  # per run, seconds; None = no limit
        # The engine's catalog, refreshed from the database for each run's model.
        self.model_catalog = model_catalog
        # Refreshes users' ChatGPT tokens for runs on their plan.
        self.chatgpt_oauth = chatgpt_oauth
        self.control = WorkerControl()
        self.execution_tasks: list[asyncio.Task[None]] = []
        self.outcome_task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self.control = WorkerControl()
        self.execution_tasks = [
            asyncio.create_task(
                run_execution_worker(
                    self.ready_queue,
                    self.outcome_queue,
                    engine=self.engine,
                    session_factory=self.session_factory,
                    time_limit=self.time_limit,
                    control=self.control,
                    model_catalog=self.model_catalog,
                    chatgpt_oauth=self.chatgpt_oauth,
                ),
                name=f"execution-worker-{index}",
            )
            for index in range(self.execution_worker_count)
        ]
        self.outcome_task = asyncio.create_task(
            run_outcome_worker(
                self.ready_queue,
                self.outcome_queue,
                session_factory=self.session_factory,
                attempts=self.save_attempts,
                transient_attempts=self.save_transient_attempts,
                retry_delay=self.save_retry_delay,
                max_retry_delay=self.save_max_retry_delay,
            ),
            name="execution-outcome-worker",
        )

    @property
    def tasks(self) -> list[asyncio.Task[None]]:
        return [*self.execution_tasks, *([self.outcome_task] if self.outcome_task else [])]

    async def stop(self) -> None:
        """Shut down in phases, so that every execution ends up with a saved (or logged) result.

        1. Stop taking new work: idle workers stop now; busy ones after their current run.
        2. Give runs in progress up to ``grace_seconds`` to finish, then interrupt the rest
           (each queues a cancelled outcome itself).
        3. Cancel the ids still waiting in the ready queue.
        4. Let the outcome worker save what is left, for up to ``drain_seconds``.
        5. Log every outcome still unsaved in full.
        """
        # 1. No new work. Nothing awaits between reading ``busy`` and cancelling, so a worker
        #    cannot pick up an id in between; one cancelled while waiting leaves it queued.
        self.control.stopping.set()
        running = [task for task in self.execution_tasks if task in self.control.busy]
        for task in self.execution_tasks:
            if task not in self.control.busy:
                task.cancel()

        # 2. Grace period for runs in progress (the outcome worker keeps saving meanwhile).
        interrupted = len(running)
        if running and self.grace_seconds > 0:
            logger.info(
                "shutdown: waiting for running executions",
                extra={"running": len(running), "grace_seconds": self.grace_seconds},
            )
            _, still_running = await asyncio.wait(running, timeout=self.grace_seconds)
            interrupted = len(still_running)
        for task in self.execution_tasks:
            task.cancel()  # no-op for the ones that already finished
        await asyncio.gather(*self.execution_tasks, return_exceptions=True)

        # 3. Ids that never started: cancel them, so none stays "created".
        queued = 0
        while not self.ready_queue.empty():
            execution_id = self.ready_queue.get_nowait()
            self.outcome_queue.put_nowait(ExecutionOutcome.interrupted(execution_id))
            self.ready_queue.task_done()
            queued += 1

        # 4. Let the outcome worker save what is left, then stop it.
        if self.outcome_task is not None:
            try:
                await asyncio.wait_for(self.outcome_queue.join(), timeout=self.drain_seconds)
            except TimeoutError:
                logger.error(
                    "shutdown: execution outcomes left unsaved",
                    extra={"unsaved": self.outcome_queue.qsize()},
                )
            self.outcome_task.cancel()
            await asyncio.gather(self.outcome_task, return_exceptions=True)
            # 5. Outcomes the worker never reached: log each in full, not just a count.
            while not self.outcome_queue.empty():
                leftover = self.outcome_queue.get_nowait()
                log_unsaved_outcome(leftover, reason="shutdown drain timeout")
                self.outcome_queue.task_done()
        logger.info(
            "execution workers stopped",
            extra={"interrupted_running": interrupted, "cancelled_queued": queued},
        )
