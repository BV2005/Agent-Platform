"""Execution service: create executions and run the pipeline steps.

Flow (both queues are created in the app lifespan and live on ``app.state``)::

    create_execution()   saves the row (with its input_prompt), commits, puts its id on ready_queue
    run_execution()      claims the row (created -> running), runs the engine on row.input_prompt,
                         puts the ExecutionOutcome (success or failure) on outcome_queue
    save_outcome()       saves the result, failure or cancellation to PostgreSQL, once

The background workers in ``app.workers.execution`` call ``run_execution`` and ``save_outcome``;
they are the only consumers of the two queues.
Like every service, this one never creates sessions: it works on the ``session`` it is given.
Task status changes are TaskService's; this service only tells it what happened.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import MutableMapping, Sequence
from dataclasses import dataclass

from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.error_handlers import engine_error_response
from app.core.exceptions import ConflictError, NotFoundError, TooManyRequestsError
from app.core.token_crypto import get_token_cipher
from app.engine.baseengine import BaseEngine
from app.engine.exceptions import EngineError, GenerationError, ProviderCredentialUnavailableError
from app.integrations.chatgpt_oauth import ChatGPTOAuthClient
from app.models.enums import ExecutionStatus
from app.models.execution import Execution
from app.models.user import User
from app.repositories.agent import AgentRepository
from app.repositories.exceptions import ModelNotFoundError
from app.repositories.execution import ExecutionRepository
from app.repositories.modelcatalog import ModelCatalogRepository
from app.repositories.user import UserRepository
from app.schemas.common import PaginationParams
from app.schemas.execution import (
    AgentSnapshot,
    ExecutionContext,
    ExecutionError,
    ExecutionPage,
    ExecutionSummary,
)
from app.schemas.providers import ModelInfo, ModelResponse
from app.services.chatgpt import ChatGPTService
from app.services.provider_connection import ProviderConnectionService
from app.services.task import TaskService

logger = logging.getLogger(__name__)

class ModelCatalogCache:
    """The engine's model catalog, keyed by (owner_id, provider, model, access), shared by all
    workers.

    ``run_execution`` refreshes the entry of each run's model from the database, so catalog
    changes made after startup apply. ``lock`` makes refreshes take turns, each one reading
    and then writing: without it, two refreshes overlapping a catalog change could finish
    out of order and leave the older value in place. Readers (the harness) need no lock: an
    entry is replaced in one step, never changed in place.
    """

    def __init__(self, entries: MutableMapping[tuple[int, str, str, str], ModelInfo]) -> None:
        self.entries = entries  # the harness's own mapping, not a copy
        self.lock = asyncio.Lock()

ACTIVE_EXECUTION_INDEX = "uq_executions_one_active_per_task"
AGENT_FOREIGN_KEY = "fk_executions_agent_id_agents"


@dataclass(frozen=True)
class ExecutionOutcome:
    """Outcome-queue item: what running one execution produced (a response or an error).

    ``cancelled`` marks an execution stopped by shutdown rather than one that failed: it is
    saved as ``cancelled``, with the ``interrupted`` error saying why.
    """

    execution_id: int
    response: ModelResponse | None = None
    context: ExecutionContext | None = None
    error: ExecutionError | None = None
    cancelled: bool = False

    @classmethod
    def interrupted(
        cls, execution_id: int, context: ExecutionContext | None = None
    ) -> ExecutionOutcome:
        """Shutdown stopped this execution before it finished (or before it started)."""
        return cls(execution_id, context=context, error=INTERRUPTED_ERROR, cancelled=True)

    def without_payload(self) -> ExecutionOutcome:
        """A minimal stand-in, used when this outcome could not be saved.

        It carries no output, context or response values (one of which may be what the database
        rejected), so it can still finish the execution and free its task. The full outcome is
        in the log by then.
        """
        if self.cancelled:
            return ExecutionOutcome.interrupted(self.execution_id)
        return ExecutionOutcome(self.execution_id, error=OUTCOME_NOT_SAVED_ERROR)


INTERRUPTED_ERROR = ExecutionError(
    code="interrupted",
    message="The server stopped before this execution finished. Create a new execution.",
)

OUTCOME_NOT_SAVED_ERROR = ExecutionError(
    code="outcome_not_saved",
    message="The run finished, but its result could not be stored. Create a new execution.",
    retryable=True,
)


def time_limit_error(time_limit: float | None) -> ExecutionError:
    """The run took longer than the configured per-run time limit."""
    return ExecutionError(
        code="execution_timeout",
        message=(
            f"The run did not finish within {time_limit:g} seconds."
            if time_limit is not None
            else "The run did not finish within its time limit."
        ),
        error_type="TimeoutError",
        retryable=True,
    )


def execution_error_from(exc: BaseException) -> ExecutionError:
    """Structured, client-safe error for a failed run, using the API's error codes."""
    if isinstance(exc, EngineError):
        _, code, public_message = engine_error_response(exc)
        return ExecutionError(
            code=code,
            message=public_message or exc.message,
            error_type=type(exc).__name__,
            retryable=getattr(exc, "retryable", None),
            details=exc.to_details(),
        )
    return ExecutionError(
        code="internal_error",
        message="An unexpected error occurred.",
        error_type=type(exc).__name__,
    )


class ExecutionService:
    def __init__(
        self,
        session: AsyncSession,
        ready_queue: asyncio.Queue[int],
        outcome_queue: asyncio.Queue[ExecutionOutcome],
        *,
        model_catalog: ModelCatalogCache | None = None,
        chatgpt_oauth: ChatGPTOAuthClient | None = None,
    ) -> None:
        self.session = session
        self.chatgpt_oauth = chatgpt_oauth
        self.ready_queue = ready_queue
        self.outcome_queue = outcome_queue
        self.model_catalog = model_catalog
        self.execution_repository = ExecutionRepository(self.session)
        self.task_service = TaskService(session)
        self.agent_repository = AgentRepository(session)
        self.user_repository = UserRepository(session)

    async def _owner_api_key(self, owner_id: int) -> str:
        """The owner's own OpenAI API key, decrypted (there is no server-wide key)."""
        return await ProviderConnectionService(
            self.session, registry=None, cipher=get_token_cipher()
        ).api_key(owner_id)

    def _chatgpt_oauth(self) -> ChatGPTOAuthClient:
        if self.chatgpt_oauth is None:
            raise ProviderCredentialUnavailableError("openai", "chatgpt")
        return self.chatgpt_oauth

    async def task_ownership_validator(self,user: User,task_id:int):
        task = await self.task_service.get_owned(user=user,task_id=task_id)
        return task
    async def create_execution(self,user: User,task_id:int,execution_input: str):
        task  = await self.task_ownership_validator(user=user,task_id=task_id)
        if task.agent_id is None:
            # The task exists; it just cannot run yet (never assigned, or its agent deleted).
            raise ConflictError("This task has no agent assigned.")
        await self._check_active_limit(user)
        agent = await self.agent_repository.get(task.agent_id)
        if agent is None:
            raise NotFoundError("Agent not found.")
        snapshot = AgentSnapshot.from_agent(agent)

        # Only one queued or running execution per task; finished ones may be run again. The
        # partial unique index decides, at INSERT time, with no separate check beforehand: a
        # check-then-insert would leave a gap in which a run finishing right after the check
        # still gets a needless 409. If that run's finish is not yet committed, the INSERT
        # waits for it and then succeeds.
        try:
            results = await self.execution_repository.create_execution(
                task_id=task.id,
                agent_id=agent.id,
                agent_config=snapshot,
                input_prompt=execution_input,
            )
        except IntegrityError as exc:
            # The rollback discards everything this request wrote: no execution row is left.
            await self.session.rollback()
            if ACTIVE_EXECUTION_INDEX in str(exc.orig):
                # The task already has an active execution (queued, running, or just created
                # by a simultaneous request).
                message = "This task already has an execution queued or running."
                raise ConflictError(message) from exc
            if AGENT_FOREIGN_KEY in str(exc.orig):
                # The agent was deleted after it was read above (a concurrent DELETE).
                raise NotFoundError("Agent not found.") from exc
            raise
        await self.task_service.record_execution_status(task.id, ExecutionStatus.CREATED)
        execution_id = results.execution_id  # assigned by the INSERT above
        try:
            await self.session.commit()
        except Exception:
            # A commit can reach the database even though it raised here (the connection
            # dropped before the acknowledgement). Such a row would never be queued, and would
            # block its task until the next restart; so look, and queue it if it is there.
            saved = await self._saved_despite_commit_error(execution_id)
            if saved is None:
                raise
            results = saved
        # Only after the commit: the worker loads the row in its own session.
        await self.ready_queue.put(execution_id)
        return results

    async def _check_active_limit(self, user: User) -> None:
        """Refuse a new run while the user already has the maximum queued or running.
        The worker pool is shared by everyone; without a cap one account could queue any
        number of runs ahead of all others. The user's row is locked first (until this
        request's commit or rollback), so simultaneous requests from the same user are
        counted one after another and cannot all slip under the limit.
        """
        limit = get_settings().max_active_executions_per_user
        await self.user_repository.lock(user.id)
        active = await self.execution_repository.count_active_for_user(user.id)
        if active >= limit:
            raise TooManyRequestsError(
                f"You already have {active} executions queued or running (the limit is "
                f"{limit}). Wait for one to finish, then try again."
            )

    async def _saved_despite_commit_error(self, execution_id: int) -> Execution | None:
        """After a commit that raised: the new execution if it was saved anyway, else None.
        If the database cannot be asked either, the execution is taken as not saved; if it was,
        the next startup cancels it (``recover_interrupted``).
        """
        try:
            await self.session.rollback()
            execution = await self.execution_repository.get_execution(execution_id)
        except Exception:  # noqa: BLE001 - the original commit error is the one to report
            logger.warning(
                "could not check whether a failed commit saved the execution",
                extra={"execution_id": execution_id},
                exc_info=True,
            )
            return None
        if execution is None or execution.status != ExecutionStatus.CREATED:
            return None
        logger.warning(
            "commit raised but the execution was saved; queued it",
            extra={"execution_id": execution_id},
        )
        return execution

    async def get_owned_execution(self, user: User, execution_id: int) -> Execution:
        """The execution, if its task belongs to ``user``; otherwise 404 (no existence leak)."""
        execution = await self.execution_repository.get_execution(execution_id)
        if execution is None:
            raise NotFoundError("Execution not found.")
        try:
            await self.task_service.get_owned(user, execution.task_id)
        except NotFoundError:
            raise NotFoundError("Execution not found.") from None
        return execution

    async def list_executions(
        self, user: User, task_id: int, params: PaginationParams
    ) -> ExecutionPage:
        """One page of one of ``user``'s tasks' executions, newest first (404 if not theirs)."""
        task = await self.task_ownership_validator(user=user, task_id=task_id)
        return await self._summary_page(user, params, task_id=task.id)

    async def list_all_executions(
        self,
        user: User,
        params: PaginationParams,
        statuses: Sequence[ExecutionStatus] | None = None,
    ) -> ExecutionPage:
        """One page of the executions of all of ``user``'s tasks, newest first."""
        return await self._summary_page(user, params, statuses=statuses)

    async def _summary_page(
        self,
        user: User,
        params: PaginationParams,
        *,
        task_id: int | None = None,
        statuses: Sequence[ExecutionStatus] | None = None,
    ) -> ExecutionPage:
        rows, total = await self.execution_repository.list_summaries(
            user.id, limit=params.limit, offset=params.offset, task_id=task_id, statuses=statuses
        )
        counts = await self.execution_repository.status_counts(user.id, task_id=task_id)
        return ExecutionPage(
            items=[ExecutionSummary.model_validate(row) for row in rows],
            total=total,
            limit=params.limit,
            offset=params.offset,
            status_counts=counts,
        )

    async def _refresh_catalog_entry(self, agent: AgentSnapshot) -> None:
        """Update the engine's catalog entry for this run's model from the database.

        Agents are validated against the live catalog table; the engine's copy was loaded at
        startup. Refreshing the one entry a run needs keeps them in step, so a model added or
        changed later is not refused (or run with outdated limits) until a restart.
        """
        catalog = self.model_catalog
        if catalog is None or agent.owner_id is None:
            return
        key = (agent.owner_id, agent.provider, agent.model, agent.access)
        repository = ModelCatalogRepository(self.session)
        # Read and write under the lock, so the last value written is the latest one read.
        async with catalog.lock:
            try:
                info = await repository.get_model(
                    agent.owner_id, agent.provider, agent.model, agent.access
                )
            except ModelNotFoundError:
                catalog.entries.pop(key, None)  # removed since: the engine refuses the run
            else:
                catalog.entries[key] = info

    async def recover_interrupted(self) -> int:
        """At startup: cancel executions left queued or running by a process that stopped.

        The queues are in memory, so nothing will ever run or finish these; left as they are,
        they would block their task (and its agent) from running again or being deleted.
        They are saved as ``cancelled`` with the error code ``interrupted``, and their tasks
        follow. Assumes one API process: its workers are the only ones running executions.
        Returns how many were cancelled.
        """
        recovered = 0
        for execution_id in await self.execution_repository.list_active_ids():
            await self.save_outcome(ExecutionOutcome.interrupted(execution_id))  # commits
            recovered += 1
        return recovered

    async def run_execution(
        self, execution_id: int, engine: BaseEngine, *, time_limit: float | None = None
    ) -> None:
        """Claim one execution, run it and put exactly one outcome on the outcome queue.

        Nothing is queued when the execution cannot be claimed (missing, or no longer
        ``created``: another worker has it). Every other path - success, engine failure,
        database failure before the call, cancellation at shutdown, exceeding ``time_limit``
        seconds - queues an outcome, so no claimed execution is left without a result.
        """
        try:
            execution = await self.execution_repository.claim(execution_id)
            if execution is None:
                logger.warning(
                    "execution not claimable (missing or already taken); skipped",
                    extra={"execution_id": execution_id},
                )
                return
            await self.task_service.record_execution_status(
                execution.task_id, ExecutionStatus.RUNNING
            )
            agent = AgentSnapshot.model_validate(execution.agent_config)
            owner = await self.execution_repository.get_run_owner(execution.task_id)
            if owner is not None:
                # The run is validated against its owner's catalog and uses their credential.
                agent = agent.model_copy(
                    update={
                        "owner_id": owner[0],
                        "anthropic_auth": owner[1],
                        "openai_auth": owner[2],
                    }
                )
            prompt = execution.input_prompt
            await self._refresh_catalog_entry(agent)
            if agent.access == "chatgpt" and agent.owner_id is not None:
                # The owner's own token (refreshed first if needed); the refresh is saved by
                # the commit below. Never stored with the execution.
                token = await ChatGPTService(
                    self.session, oauth=self._chatgpt_oauth(), cipher=get_token_cipher()
                ).access_token(agent.owner_id)
                agent = agent.model_copy(update={"access_token": SecretStr(token)})
            elif agent.provider == "openai" and agent.owner_id is not None:
                # The owner's own API key: there is no server-wide OpenAI key.
                api_key = await self._owner_api_key(agent.owner_id)
                agent = agent.model_copy(update={"access_token": SecretStr(api_key)})
            # The commit also hands the connection back to the pool: none is held during the
            # model call, which can take minutes.
            await self.session.commit()
        except Exception as exc:  # noqa: BLE001 - a failure to start is recorded too
            logger.exception("execution could not be started", extra={"execution_id": execution_id})
            # Queue the outcome first: the rollback awaits the database, and a cancel or an
            # error there must not leave the execution without one.
            self.outcome_queue.put_nowait(
                ExecutionOutcome(execution_id, error=execution_error_from(exc))
            )
            try:
                await self.session.rollback()
            except Exception:  # noqa: BLE001 - the session is discarded on close anyway
                logger.warning(
                    "rollback after a failed start failed", extra={"execution_id": execution_id}
                )
            return
        except asyncio.CancelledError:
            # Shutdown cancelled the claim: record it, then let the cancellation through.
            self.outcome_queue.put_nowait(ExecutionOutcome.interrupted(execution_id))
            raise
        context = ExecutionContext(execution_id=execution_id)
        try:
            # None: no limit. Provider timeouts arrive as ProviderTimeoutError (an EngineError);
            # a bare TimeoutError here can only be this deadline.
            async with asyncio.timeout(time_limit):
                response, context = await engine.execute(
                    context=context, agent=agent, execution_input=prompt
                )
            outcome = ExecutionOutcome(execution_id, response=response, context=context)
        except asyncio.CancelledError:
            # Shutdown cancelled the model call: record it, then let the cancellation through.
            self.outcome_queue.put_nowait(ExecutionOutcome.interrupted(execution_id, context))
            raise
        except TimeoutError:
            logger.warning(
                "execution exceeded its time limit",
                extra={"execution_id": execution_id, "time_limit": time_limit},
            )
            outcome = ExecutionOutcome(
                execution_id, context=context, error=time_limit_error(time_limit)
            )
        except Exception as exc:  # noqa: BLE001 - every failure is recorded on the execution
            logger.log(
                logging.WARNING if isinstance(exc, EngineError) else logging.ERROR,
                "execution failed",
                exc_info=not isinstance(exc, EngineError),
                extra={"execution_id": execution_id, "error_class": type(exc).__name__},
            )
            # The model answered but the result was unusable: keep its text and usage.
            partial = exc.response if isinstance(exc, GenerationError) else None
            outcome = ExecutionOutcome(
                execution_id, response=partial, context=context, error=execution_error_from(exc)
            )
        await self.outcome_queue.put(outcome)

    async def save_outcome(self, outcome: ExecutionOutcome) -> None:
        """Save one outcome: completed, failed or cancelled, then the task status to match.

        Idempotent: the repository finishes an execution only while it is still ``created`` or
        ``running``, in one atomic statement. An execution that has already finished is left
        as it is, and so is its task - e.g. on a retry after a commit whose reply was lost.
        """
        repository = self.execution_repository
        execution_id = outcome.execution_id
        if outcome.cancelled:
            execution = await repository.save_cancellation(
                execution_id, outcome.error or INTERRUPTED_ERROR, outcome.context
            )
        elif outcome.error is None and outcome.response is not None:
            execution = await repository.save_result(
                execution_id,
                outcome.response.task_output,
                outcome.context,
                response=outcome.response,
            )
        else:
            error = outcome.error or ExecutionError(code="internal_error", message="No response.")
            execution = await repository.save_failure(
                execution_id, error, outcome.context, response=outcome.response
            )
        if execution is None:
            existing = await repository.get_execution(execution_id)
            if existing is None:
                logger.warning(
                    "execution vanished before saving", extra={"execution_id": execution_id}
                )
            else:
                logger.info(
                    "execution already finished; outcome not applied again",
                    extra={"execution_id": execution_id, "status": str(existing.status)},
                )
            return
        await self.task_service.record_execution_status(execution.task_id, execution.status)
        await self.session.commit()
