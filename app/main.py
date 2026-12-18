"""Application factory."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.error_handlers import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from app.core.token_crypto import get_token_cipher
from app.db.instance_lock import InstanceLock
from app.db.session import dispose_engine, get_session_factory
from app.engine.executionengine import ExecutionEngine
from app.engine.providers.factory import ProviderFactory
from app.harness.default_harness import DefaultHarness
from app.integrations.chatgpt_oauth import ChatGPTOAuthClient
from app.repositories.modelcatalog import ModelCatalogRepository
from app.services.chatgpt_signin import ChatGPTSignInManager
from app.services.execution import ExecutionOutcome, ExecutionService, ModelCatalogCache
from app.services.provider_connection import after_chatgpt_sign_in
from app.workers.execution import ExecutionWorkers

logger = logging.getLogger("app")

TAGS_METADATA = [
    {"name": "Authentication", "description": "Register, log in/out and change password."},
    {"name": "Users", "description": "The authenticated user's own profile and resources."},
    {
        "name": "Agents",
        "description": "Agent configurations (provider, model, prompt, parameters). A task runs "
        "with its agent through the Executions endpoints.",
    },
    {"name": "Tasks", "description": "Tasks, optionally linked to the agent that runs them."},
    {
        "name": "Executions",
        "description": "Run a task's agent on a prompt and read the stored result or error.",
    },
    {
        "name": "Providers",
        "description": "Connect a provider with your own API key or ChatGPT sign-in.",
    },
    {"name": "Health", "description": "Liveness and readiness probes."},
]


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    factory = ProviderFactory()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger.info("starting", extra={"environment": settings.environment})
        registry = factory.registry
        app.state.provider_registry = registry
        workers: ExecutionWorkers | None = None
        # Sign in with ChatGPT: one HTTP client for OpenAI's auth endpoints, and the sign-in
        # manager that opens the loopback listener while a sign-in is in progress.
        chatgpt_oauth = ChatGPTOAuthClient()
        app.state.chatgpt_oauth = chatgpt_oauth
        chatgpt_signin = ChatGPTSignInManager(
            get_session_factory(),
            oauth_client=chatgpt_oauth,
            cipher=get_token_cipher(),
            port=settings.chatgpt_callback_port,
            on_signed_in=partial(
                after_chatgpt_sign_in,
                get_session_factory(),
                registry=registry,
                oauth=chatgpt_oauth,
                cipher=get_token_cipher(),
            ),
        )
        app.state.chatgpt_signin = chatgpt_signin
        instance_lock = InstanceLock(
            get_session_factory(), wait_seconds=settings.instance_lock_wait_seconds
        )
        try:
            # 0. One API process per database (see app.db.instance_lock): taken before step 8
            #    cancels executions left over by a previous process.
            await instance_lock.acquire()
            # 1. (No shared seed models: every user has their own catalog.)
            # 2. Populate the ProviderRegistry with an adapter per configured API key.
            factory.initialize_providers()
            # 3. Load every user's catalog, keyed by (owner, provider, model, access). The execution
            #    workers refresh each run's entry from the database, so later changes apply.
            async with get_session_factory()() as session:
                model_catalog = await ModelCatalogRepository(session).get_all_models()
            # 4-6. Build the harness and engine and expose the engine to request handlers.
            harness = DefaultHarness(provider_registry=registry, model_catalog=model_catalog)
            app.state.execution_engine = ExecutionEngine(harness)
            # 7. Execution queues: create_execution() puts ids on ready_queue; execution
            #    workers put outcomes (successes and failures) on outcome_queue.
            ready_queue: asyncio.Queue[int] = asyncio.Queue()
            outcome_queue: asyncio.Queue[ExecutionOutcome] = asyncio.Queue()
            app.state.ready_queue = ready_queue
            app.state.outcome_queue = outcome_queue
            # 8. Executions left queued or running when the process last stopped will never
            #    run (the queues were in memory): cancel them, or their tasks stay blocked.
            async with get_session_factory()() as session:
                recovered = await ExecutionService(
                    session, ready_queue, outcome_queue
                ).recover_interrupted()
            if recovered:
                logger.warning(
                    "interrupted executions cancelled at startup", extra={"count": recovered}
                )
            # 9. Background workers, independent of requests: they share the engine built
            #    above and open their own sessions from the application's session factory.
            workers = ExecutionWorkers(
                ready_queue,
                outcome_queue,
                engine=app.state.execution_engine,
                session_factory=get_session_factory(),
                time_limit=settings.execution_time_limit_seconds,
                grace_seconds=settings.shutdown_grace_seconds,
                # The harness's own dict, refreshed per run under one shared lock.
                model_catalog=ModelCatalogCache(model_catalog),
                chatgpt_oauth=chatgpt_oauth,
            )
            workers.start()
            app.state.execution_workers = workers
            logger.info(
                "execution engine ready",
                extra={
                    "providers": sorted(registry.providers),
                    "catalog_models": len(model_catalog),
                    "execution_workers": workers.execution_worker_count,
                },
            )
            yield
        finally:
            # Workers stop first: they still need the provider clients and the database. The
            # clients and the database pool are closed even if stopping fails or is cancelled.
            try:
                try:
                    if workers is not None:
                        await workers.stop()
                finally:
                    await chatgpt_signin.shutdown()
                    await chatgpt_oauth.close()
            finally:
                try:
                    await registry.close_all()
                finally:
                    try:
                        await instance_lock.release()  # last: no work of ours is left
                    finally:
                        await dispose_engine()
        logger.info("stopped")

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Phase 2: authentication, users, agent configurations, tasks and executions. "
            "Creating an execution stores the prompt and an agent snapshot and queues it for "
            "the execution engine (OpenAI / Anthropic).\n\n"
            "Authenticate with `POST /api/v1/auth/login`, then click **Authorize** and paste "
            "the access token."
        ),
        openapi_tags=TAGS_METADATA,
        debug=settings.debug,
        lifespan=lifespan,
    )

    register_exception_handlers(app)

    # Middleware order: the last one added is the outermost.
    app.add_middleware(RequestContextMiddleware)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=[REQUEST_ID_HEADER],
            allow_credentials=False,  # bearer tokens travel in a header, not cookies
        )

    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
