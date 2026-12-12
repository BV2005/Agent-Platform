# Architecture

## System overview

```mermaid
flowchart LR
    Client[HTTP client / Swagger UI] -->|JWT Bearer| MW

    subgraph API[FastAPI application]
        MW[Middleware<br/>request-id, logging, CORS] --> R[API / route layer<br/>schemas, deps, status codes]
        R --> S[Service layer<br/>business rules, ownership,<br/>transactions]
        S --> Repo[Repository layer<br/>queries &amp; CRUD only]
        S -->|ids| Q[[ready_queue / outcome_queue<br/>app.state, in-memory]]
        Q --> W[Workers<br/>2 execution + 1 outcome,<br/>own sessions]
        W --> S
        S --> Eng[ExecutionEngine]
        Eng --> H[DefaultHarness<br/>model request, limits,<br/>context update]
        H --> PR[ProviderRegistry<br/>OpenAI &amp; Anthropic adapters]
        H -.-> Cat[Model catalog snapshot]
        EH[Central exception handlers] -.-> R
    end

    PR -->|HTTPS| LLM[(OpenAI / Anthropic APIs)]
    Repo --> DB[(PostgreSQL<br/>SQLAlchemy 2 async + asyncpg)]
    Alembic[Alembic migrations] --> DB
```
## Layers and their rules

| Layer | Lives in | Responsible for | Must not |
|---|---|---|---|
| API / route | `app/api` | HTTP, validation (Pydantic), DI, status codes | contain business logic or queries |
| Service | `app/services` | business rules, **ownership checks**, **commit/rollback** | build SQL, know about HTTP |
| Repository | `app/repositories` | queries, CRUD, filtering, pagination | contain business rules, commit |
| Engine / harness | `app/engine`, `app/harness` | execution engine, model catalog, parameter validation, provider registry & adapters, error translation | manage HTTP or DB transactions |
| Database | `app/db`, `app/models`, `alembic` | engine, session, ORM models, migrations | — |

Cross-cutting code (`app/core`): settings, security (hashing/JWT), logging, request-ID middleware,
exception hierarchy and handlers.

## Startup & Request flow

* **Lifespan (`app/main.py`):** synchronizes `INITIAL_MODEL_CATALOG` into `model_catalog`, initializes configured providers (`OpenAIAdapter`, `AnthropicAdapter`) via `ProviderFactory` into `app.state.provider_registry`, loads the catalog snapshot, builds `DefaultHarness` -> `ExecutionEngine` (`app.state.execution_engine`), creates `app.state.ready_queue` and `app.state.outcome_queue`, starts the background workers (`ExecutionWorkers`, on `app.state.execution_workers`), and on shutdown stops the workers gracefully before closing adapters / disposing the DB engine.
* **Authenticated request:**
  1. `RequestContextMiddleware` assigns / accepts an `X-Request-ID`.
  2. `get_current_user` verifies the JWT signature + expiry, checks the revocation list and the
     user's `token_version`, then loads the user.
  3. The route calls a service method with the *authenticated user object* (never a client-supplied id).
  4. The service verifies ownership (`resource.user_id == user.id`), validates against `model_catalog` / `ModelConfigValidator` where applicable, mutates through repositories and commits. Any exception triggers a rollback in `get_session`.
  5. Errors anywhere become `{"error": {code, message, details, request_id}}`.

## Execution flow

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    participant API as Executions API
    participant S as ExecutionService
    participant T as TaskService
    participant DB as PostgreSQL
    participant RQ as ready_queue
    participant W as Execution worker
    participant E as ExecutionEngine + DefaultHarness
    participant P as OpenAI / Anthropic
    participant OQ as outcome_queue
    participant O as Outcome worker

    C->>API: POST /tasks/:id/executions (input_prompt)
    API->>S: create_execution(user, task_id, prompt)
    S->>DB: task owned? no created/running execution?
    S->>DB: INSERT execution (created, prompt, agent snapshot)
    Note over S,DB: partial unique index: a simultaneous INSERT fails, 409
    S->>T: record_execution_status(created)
    T->>DB: task -> pending
    S->>DB: COMMIT
    S->>RQ: put(execution_id)
    API-->>C: 201 ExecutionRead (status created)

    W->>RQ: get() -> execution_id (own session)
    W->>S: run_execution(id, engine)
    S->>DB: UPDATE ... SET running WHERE status = created RETURNING
    S->>T: record_execution_status(running)
    S->>DB: task -> in_progress, COMMIT
    S->>E: execute(context, agent snapshot, input_prompt)
    E->>P: model request (limits from model catalog)
    P-->>E: response or provider error
    E-->>S: (ModelResponse, context) or typed EngineError
    S->>OQ: put(ExecutionOutcome)
    O->>OQ: get() -> outcome (own session, retried)
    O->>S: save_outcome(outcome)
    S->>DB: final_output + usage, or structured error
    S->>T: record_execution_status(completed / failed)
    S->>DB: task -> completed / failed, COMMIT
    C->>API: GET /executions/:id
```

* **Data flow:** the prompt is stored on the execution row; the queues carry only execution ids and
  outcomes. Services never open sessions: request handlers get one from `get_session`, each worker
  job opens its own from the application's session factory.
* **Task status:** `TaskService.record_execution_status` is the only code that changes a task's
  status (clients cannot set it); it checks the transition and runs in the execution's transaction.
* **No double runs:** the partial unique index `uq_executions_one_active_per_task` allows one
  `created`/`running` execution per task, and the atomic claim lets exactly one worker run an id.
  A task with an active execution cannot be deleted (`409`).
* **Failures:** engine errors become an `ExecutionError` with the API's error codes
  (`engine_error_response` in `app/core/error_handlers.py`); unexpected errors become
  `internal_error`; a failure before the model call is recorded too.
* **Saving outcomes:** retried with backoff in fresh sessions: until shutdown while the database
  is unreachable or overloaded (including pool timeouts and SQLSTATE 08/53/57P), 3 attempts for
  other errors, counted separately. If it still fails, the whole outcome is logged at `ERROR`
  level and the execution is finished as `failed` / `outcome_not_saved` without its payload, so it
  never stays active and blocks its task until a restart.
* **Per-user limit:** creating an execution locks the user's row and counts their active runs;
  beyond `MAX_ACTIVE_EXECUTIONS_PER_USER` the request gets `429`, so one account cannot fill the
  shared queue.
* **Finished once:** results are written with `UPDATE ... WHERE status IN ('created', 'running')
  RETURNING`, so a completed, failed or cancelled execution is never overwritten, and saving the
  same outcome twice (a retry after a lost commit reply) changes neither the execution nor its
  task.

## Worker lifecycle and recovery

| Event | What happens |
|---|---|
| Startup | lifespan builds the engine, creates both queues, cancels executions left `created` / `running` by the previous process (error code `interrupted`), then starts 2 execution workers + 1 outcome worker |
| Request | `create_execution` commits the row, then queues its id. If the commit raises, it checks whether the row was saved anyway (acknowledgement lost) and queues it if so |
| Graceful shutdown | (1) no new executions start; (2) running ones get `SHUTDOWN_GRACE_SECONDS` (20 s) to finish, then are interrupted; (3) ids still queued are not started; interrupted and never-started executions are saved as `cancelled` with error code `interrupted`; (4) the outcome worker drains its queue (up to 10 s) and stops; (5) outcomes still unsaved are logged in full; then providers and the DB engine are closed |
| Crash / kill | queued ids and runs in progress are lost; the next startup cancels those rows (error code `interrupted`), so their tasks can run and be deleted again |
| Several processes | not allowed: each process has its own in-memory queues, and a starting process cancels leftover runs. An advisory lock (`app/db/instance_lock.py`), taken first at startup and held until shutdown, makes a second process wait up to `INSTANCE_LOCK_WAIT_SECONDS` for the first to stop, then fail to start |

* **Agent endpoints:** `AgentService.get_status` / `get_output` describe the agent itself and
  answer `unavailable`; per-run status and output are on executions.