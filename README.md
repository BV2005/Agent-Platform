# AGENT_PLATFORM

Secure, modular FastAPI + PostgreSQL backend for users, agent configurations, tasks and LLM executions.

**Phase 2** adds executions: `POST /api/v1/tasks/{task_id}/executions` stores a prompt together with a
snapshot of the task's agent and queues it for the execution engine, which calls OpenAI or Anthropic
through a model-aware harness and stores the final output or a structured error on the execution.

**Stack:** FastAPI - SQLAlchemy 2 (async) + asyncpg - PostgreSQL 16 - Alembic - Pydantic v2 -
PyJWT + Argon2id - OpenAI & Anthropic SDKs - pytest / pytest-asyncio - Docker Compose.

## Quick start (Docker)

```bash
docker compose up --build        # Postgres + API; migrations run on boot
```

* API docs (Swagger): http://localhost:8000/docs - ReDoc: `/redoc` - OpenAPI: `/openapi.json`
* Health: `GET /api/v1/health` (liveness), `GET /api/v1/health/ready` (checks the database)
* Tests: `docker compose run --rm api pytest`  (or `make test`)

The compose file ships a development-only `SECRET_KEY`; set your own with `SECRET_KEY=... docker compose up`.
Set `TOKEN_ENCRYPTION_KEY` (a Fernet key) to let users connect OpenAI; each user's own API key or
ChatGPT tokens are stored encrypted with it. There is no server-wide OpenAI key.

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### Connecting OpenAI (Models page)

There are no built-in models. On the Models page each user picks a provider (OpenAI is the only
one offered for now) and connects it one of two ways:

* **Use API key** - they paste their own OpenAI API key. The server checks it by listing models,
  stores it encrypted and shows only its last 4 characters. Runs are billed to their API account.
* **Continue with ChatGPT** - OpenAI's sign-in page opens in a new tab and they sign in to their
  ChatGPT account. OpenAI sends the browser back to a temporary listener on
  `http://127.0.0.1:1455/auth/callback` (`CHATGPT_CALLBACK_PORT`), open only while a sign-in is in
  progress, so the browser and the server must be on the same computer, and nothing else (such as
  the Codex CLI's own sign-in) may be using that port at the time. Runs count against their ChatGPT
  plan; these models take no parameters (OpenAI rejects them on plan usage). OpenAI allows plan
  usage for open-source and locally run apps; a hosted service needs OpenAI's approval.

Either way, the models the connection can use are retrieved and listed (no models are added by
hand), and **Refresh models** retrieves them again. Connecting the other way replaces the current
connection. Disconnecting deletes the saved key or tokens and hides those models; when agents use
them, a warning page lists those agents first, with **Disconnect** and **Reconnect**.

Anthropic support stays in the code (set `ANTHROPIC_API_KEY` to register it) but is not offered on
the Models page.

## Local setup (without Docker)

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env             # set SECRET_KEY, DATABASE_URL and TOKEN_ENCRYPTION_KEY
alembic upgrade head
uvicorn app.main:app --reload
pytest                           # needs PostgreSQL; creates the test database automatically
```

The database role in `DATABASE_URL` needs `CREATEDB` for the test-suite to create its database.

## Project layout

```
app/
  main.py               application factory + lifespan (catalog sync, providers, harness, engine, queues)
  core/                 config, security (argon2/JWT), logging, middleware, exceptions + handlers
  db/                   declarative base, async engine/session factory, get_session dependency
  models/               SQLAlchemy models: User, Agent, Task, Execution, ModelCatalog, RevokedToken
  schemas/              Pydantic request/response models (pagination, error envelope, providers, executions)
  repositories/         queries & CRUD only
  services/             business rules, ownership checks, transactions; ExecutionService runs the pipeline
  engine/               ExecutionEngine, model catalog, config validation, typed errors, provider adapters
  harness/              DefaultHarness: builds the model request, applies model limits, tracks context
  workers/              background execution and outcome workers (started/stopped by the lifespan)
  api/                  deps (get_current_user, services, pagination, provider registry) and v1 routers
alembic/                async env + migrations 0001_initial_schema .. 0007_execution_usage_and_active_index
tests/                  unit & integration tests (most against real PostgreSQL)
docs/                   architecture, ER diagram, ADRs, traceability
```

## API summary (`/api/v1`)

| Area | Endpoints |
|---|---|
| Auth | `POST /auth/register` - `POST /auth/login` - `POST /auth/logout` - `POST /users/me/password` |
| Users | `GET/PATCH/DELETE /users/me` - `GET /users/me/agents` - `GET /users/me/tasks` |
| Agents | `POST/GET /agents` - `GET/PATCH/DELETE /agents/{id}` - `GET /agents/{id}/status` - `/output` - `/tasks` |
| Tasks | `POST/GET /tasks` (filters: `status`, `agent_id`) - `GET/PATCH/DELETE /tasks/{id}` (status is read-only) |
| Executions | `POST/GET /tasks/{task_id}/executions` - `GET /executions` - `GET /executions/{execution_id}` |

Lists are paginated with `?limit=` (1-100, default 20) and `?offset=`, newest first:
`{"items": [...], "total": 42, "limit": 20, "offset": 0}`. Execution lists also return
`status_counts` and hold summaries (see below).

Errors always look like `{"error": {"code", "message", "details", "request_id"}}`.

## Executions

All execution endpoints require a Bearer token and only see the caller's own tasks; anything else
is `404`, exactly like a missing resource.

### `POST /tasks/{task_id}/executions` - run a task

The task must belong to the caller and be linked to an agent. Request:

```json
{ "input_prompt": "Summarize the Q3 report in five bullet points." }
```

`input_prompt` is required, trimmed, 1-100 000 characters; unknown fields are rejected (`422`).

Response `201 Created` (an `ExecutionRead`):

```json
{
  "execution_id": 12,
  "task_id": 4,
  "agent_id": 2,
  "agent_config": {
    "name": "Researcher",
    "description": "Finds things out",
    "provider": "openai",
    "model": "your-model-id",
    "system_prompt": "You are a careful researcher.",
    "config": { "temperature": 0.2, "max_tokens": 2048 }
  },
  "input_prompt": "Summarize the Q3 report in five bullet points.",
  "status": "created",
  "final_output": null,
  "error": null,
  "execution_context": null,
  "input_tokens": null,
  "output_tokens": null,
  "stop_reason": null,
  "response_model": null,
  "provider_request_id": null,
  "started_at": null,
  "completed_at": null,
  "created_at": "2026-12-09T12:00:00Z",
  "updated_at": "2026-12-09T12:00:00Z"
}
```

`agent_config` is a snapshot taken at creation, so later edits to the agent do not change a run.

| Status | When |
|---|---|
| `404 not_found` | task missing / not yours, or its agent was deleted during the request |
| `409 conflict` | the task already has an execution that is `created` or `running`, or has no agent assigned |
| `429 too_many_requests` | you already have `MAX_ACTIVE_EXECUTIONS_PER_USER` (default 5) executions queued or running |
| `422 validation_error` | bad body or ids |

The execution workers are shared by all users, so each user may have at most
`MAX_ACTIVE_EXECUTIONS_PER_USER` executions queued or running at once. The check locks the user's
row, so simultaneous requests cannot all slip under the limit.

### `GET /executions` and `GET /tasks/{task_id}/executions` - execution lists

`200` with a page of `ExecutionSummary`, newest first: all of your executions, or one task's
(`404` if the task is not yours). `GET /executions` also takes `?status=` (repeatable, e.g.
`?status=failed&status=cancelled`).

```json
{
  "items": [
    {
      "execution_id": 12, "task_id": 4, "task_name": "Summarise report", "agent_id": 2,
      "agent_name": "Researcher", "model": "your-model-id", "status": "completed",
      "input_preview": "Summarize the Q3 report in five bullet points.", "error": null,
      "input_tokens": 812, "output_tokens": 164, "stop_reason": "end_turn",
      "response_model": "your-model-id", "started_at": "...", "completed_at": "...",
      "created_at": "...", "updated_at": "..."
    }
  ],
  "total": 1, "limit": 20, "offset": 0,
  "status_counts": { "created": 0, "running": 0, "completed": 1, "failed": 0, "cancelled": 0 }
}
```

Summaries leave out the large fields (full prompt, output, agent snapshot, context): only the
first 200 characters of the prompt are read, in SQL. `status_counts` ignores the `status` filter.

### `GET /executions/{execution_id}` - one execution

`200` with an `ExecutionRead`. `404` if it does not exist or its task is not yours.

### Lifecycle and results

| Execution status | Task status | Set when | Fields filled |
|---|---|---|---|
| `created` | `pending` | the execution is created and queued | `input_prompt`, `agent_config` |
| `running` | `in_progress` | a worker picks it up, before the model call | `started_at` |
| `completed` | `completed` | the model answered | `final_output`, `execution_context`, usage (`input_tokens`, `output_tokens`, `stop_reason`, `response_model`, `provider_request_id`), `completed_at` |
| `failed` | `failed` | the call failed | `error`, `execution_context`, `completed_at` |

The execution and its task change status in the same transaction; `TaskService` owns every task-status
change, and clients cannot set a task's status (`status` in a task body is a `422`). A task with an
execution `created` or `running` cannot be deleted (`409`) until that execution finishes. A completed run stores the
conversation in `execution_context`:

```json
{
  "execution_id": 12,
  "conversation_history": [
    { "input_prompt": "Summarize the Q3 report...", "output_prompt": "- Revenue grew 12%..." }
  ]
}
```

A failed run stores a structured `error` that uses the API's error codes, for example:

```json
{
  "code": "provider_rate_limited",
  "message": "The model provider is rate limiting requests. Try again later.",
  "error_type": "RateLimitError",
  "retryable": true,
  "details": {
    "provider": "openai",
    "provider_request_id": "req_abc123",
    "retryable": true,
    "retry_after": 20.0
  }
}
```

Codes include `context_length_exceeded`, `output_truncated`, `content_refused`,
`incomplete_response`, `provider_unavailable`, `provider_rejected_request`, `provider_auth_failed`,
`provider_quota_exhausted`, `provider_rate_limited`, `provider_timeout`, `bad_gateway` and
`internal_error`. Provider error text is never passed through to clients.

### Pipeline and workers

```
POST /tasks/{id}/executions -> ExecutionService.create_execution()   row + task pending, commit
                            -> ready_queue (execution ids)
execution workers (x2)      -> ExecutionService.run_execution()      atomic claim -> running,
                                                                     ExecutionEngine -> harness -> provider
                            -> outcome_queue (ExecutionOutcome: response or error)
outcome worker              -> ExecutionService.save_outcome()       result / error + usage, task status, commit
```

The lifespan creates both queues (`app.state.ready_queue`, `app.state.outcome_queue`) and starts the
workers (`app.workers.execution.ExecutionWorkers`, kept on `app.state.execution_workers`). They run
independently of HTTP requests, share the one `ExecutionEngine` built at startup, and open their own
session per job from the application's session factory. The prompt travels in the database row; the
queues carry only ids and outcomes.

* **Claiming is atomic:** `UPDATE ... WHERE status = 'created' RETURNING`, so an execution is never
  run twice, even if its id is queued twice.
* **One active execution per task** is enforced by a partial unique index, so simultaneous POSTs
  cannot both start a task (the loser gets `409`).
* **Saving outcomes:** a failed save is retried in a fresh session, with backoff capped at 30 s.
  While the database is unreachable or overloaded (connection errors, pool timeouts, SQLSTATE
  classes 08, 53 and 57P such as "starting up") it keeps retrying until shutdown; other errors get
  3 attempts, counted separately. An outcome that still cannot be saved is logged in full at
  `ERROR` level, and the execution is then finished as `failed` with code `outcome_not_saved`
  (no output), so it does not stay active and block its task.
* **An execution finishes once:** the result is written with
  `UPDATE ... WHERE status IN ('created', 'running')`, so a finished execution is never overwritten
  and a repeated save (e.g. a retry after a lost commit reply) changes nothing.

**Shutdown (graceful):** no new executions are started; running ones get `SHUTDOWN_GRACE_SECONDS`
(default 20 s) to finish, after which they are interrupted; ids still waiting in `ready_queue` are
not started. Interrupted and never-started executions are saved as `cancelled` with error code
`interrupted`, and can simply be run again. The outcome worker then gets up to 10 s to save what is
left. Under Docker, `stop_grace_period` (40 s in `docker-compose.yml`) must cover both.

> **Recovery limits:** the queues are in-memory. After a crash (not a clean shutdown), executions left
> `created` or `running` are cancelled at the next startup (error code `interrupted`); their tasks move
> to `cancelled` and can be run again. Only one API process runs per database: each process has its
> own queues, and a starting process cancels leftover runs. This is enforced with a PostgreSQL advisory
> lock: a second process (`--workers N`, another container, a deploy that overlaps the old one) waits up
> to `INSTANCE_LOCK_WAIT_SECONDS` (60) for the first to stop, then fails to start.
### Try it

```bash
B=http://localhost:8000/api/v1
curl -X POST $B/auth/register -H 'content-type: application/json' \
     -d '{"email":"me@example.com","password":"Sup3rSecret!"}'
TOKEN=$(curl -s -X POST $B/auth/login -H 'content-type: application/json' \
     -d '{"email":"me@example.com","password":"Sup3rSecret!"}' | python -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
AGENT=$(curl -s -X POST $B/agents -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
     -d '{"name":"Researcher","provider":"openai","model":"your-model-id","config":{"max_tokens":2048}}' \
     | python -c 'import sys,json;print(json.load(sys.stdin)["id"])')
TASK=$(curl -s -X POST $B/tasks -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
     -d "{\"name\":\"Q3 summary\",\"agent_id\":$AGENT}" | python -c 'import sys,json;print(json.load(sys.stdin)["id"])')
curl -X POST $B/tasks/$TASK/executions -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
     -d '{"input_prompt":"Summarize the Q3 report in five bullet points."}'
curl $B/tasks/$TASK/executions -H "authorization: Bearer $TOKEN"
```

## Design decisions worth knowing

* **Ownership:** another user's resource returns `404`, indistinguishable from a missing one. The user comes only from the verified JWT; bodies containing `user_id` are rejected (`422`).
* **Model catalog & config validation:** each user has their own `model_catalog`, filled with the models their provider connection retrieves (`/providers`; no models are built in or added by hand). Creating or updating an agent validates `(provider, model)` and `config` parameters against the catalog (`422` with code `unprocessable` on unknown models or unsupported parameters). `PATCH /agents/{id}` merges `config` fields into the existing configuration. The harness loads the catalog at startup, and each run refreshes its model's entry from the database, so catalog changes apply without a restart.
* **Execution engine:** the lifespan builds `ProviderRegistry` (one adapter per configured API key) -> `DefaultHarness` -> `ExecutionEngine` and stores the engine on `app.state.execution_engine`. Provider SDK errors are translated into typed engine errors; transient ones are retried by the SDKs (`PROVIDER_MAX_RETRIES`).
* **Agent status/output:** `GET /agents/{id}/status` and `/output` describe the agent, not a run, and report `unavailable`; per-run status and output live on executions.
* **Logout:** the token's `jti` goes on a deny-list (`revoked_tokens`). **Password change** bumps `users.token_version`, invalidating all earlier tokens - log in again afterwards.
* **Deletion:** deleting a user cascades to their agents and tasks (and from tasks to executions); deleting an agent deletes its executions and keeps its tasks, with `agent_id` set to `NULL`; it is refused (`409`) while one of its executions is queued or running.
* **Transactions:** services commit; repositories only flush; `get_session` rolls back on any error. Services never create sessions; they use the one they are given.
* **Additions to the spec's schema:** `users.full_name` (profile updates), `users.token_version`, `agents.config` JSONB (runtime parameters), `revoked_tokens`, `model_catalog`, and `executions`. Task statuses: `pending`, `in_progress`, `completed`, `failed`, `cancelled`. Execution statuses: `created`, `running`, `completed`, `failed`, `cancelled`.
* **Not yet wired / out of scope:** execution cancellation, a durable/multi-process queue, refresh tokens, rate limiting/lockout, e-mail verification, password reset, roles.

## Migrations

```bash
alembic upgrade head
alembic revision --autogenerate -m "describe change"   # review the generated file!
alembic downgrade -1
```
`tests/test_migrations.py` checks upgrade -> no drift from the models -> downgrade on a scratch database.
`0005` adds execution results, errors and lifecycle timestamps; `0006` adds `executions.input_prompt`;
`0007` adds token usage / provider metadata and the one-active-execution-per-task index (any older
duplicate active executions are first failed with code `superseded`)
(backfilled from the stored conversation for existing rows).

## Configuration (environment variables)

See `.env.example`. Notable: `SECRET_KEY` (required, >= 32 chars; placeholder values are rejected when
`ENVIRONMENT=production`), `DATABASE_URL` (`postgresql+asyncpg://...`), `ACCESS_TOKEN_EXPIRE_MINUTES`,
`CORS_ORIGINS` (comma-separated or JSON list; empty disables CORS), `ANTHROPIC_API_KEY`,
`TOKEN_ENCRYPTION_KEY` (required to connect OpenAI: encrypts each user's API key and ChatGPT tokens), `CHATGPT_CALLBACK_PORT` (default 1455),
`PROVIDER_MAX_RETRIES` (SDK retries for transient failures, default 2), `PROVIDER_TIMEOUT_SECONDS`
(default 600), `MAX_ACTIVE_EXECUTIONS_PER_USER` (default 5), `PASSWORD_HASH_WORKERS` /
`PASSWORD_HASH_MAX_WAITING` (password hashing runs on its own small thread pool; beyond it, login
and registration get `429`), `LOG_LEVEL`, `LOG_JSON`.

See `docs/traceability.md` for requirement -> code -> test mapping and `docs/architecture.md` for diagrams.
