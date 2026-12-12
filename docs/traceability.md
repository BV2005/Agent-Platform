# Requirement traceability

| Requirement | Implementation | Tests |
|---|---|---|
| AUTH-01/02 register, no duplicates | `services/auth.py::register`, unique index `ix_users_email` | `test_auth.py` (register, duplicate, validation), `test_api_behaviour.py` (race -> 409) |
| AUTH-03 hashing | `core/security.py` (Argon2id) | `test_password_is_stored_hashed` |
| AUTH-04/05 login + JWT | `services/auth.py::login`, `core/security.py` | `test_login_returns_jwt`, `test_invalid_credentials_are_indistinguishable` |
| AUTH-06 token validation | `api/deps.py::get_current_user`, `AuthService.authenticate` | malformed / expired / forged / `alg=none` tests; every endpoint 401 without token |
| AUTH-07 logout | `revoked_tokens` deny-list | `test_logout_invalidates_only_that_token` |
| AUTH-08 change password | `services/auth.py::change_password` (+ `token_version`) | `test_change_password_*` |
| USER-01..05 | `api/v1/users.py`, `services/user.py` | `test_users.py` |
| AGENT-01..06 | `api/v1/agents.py`, `services/agent.py` | `test_agents.py`, `test_authorization.py` |
| AGENT-07/08 status/output interface (agent-level; runs are tracked on executions) | `services/agent.py::get_status`, `get_output` | `test_status_and_output_do_not_imply_execution`, `test_null_runtime_is_truthful` |
| Model catalog & config validation | `engine/model_catalog.py`, `engine/model_config.py`, `repositories/modelcatalog.py`, `services/agent.py` | `test_provider_integration.py`, `test_agents.py` |
| Provider adapters & registry | `engine/providers/` (`factory.py`, `registry.py`, `adapters/`) | `test_provider_integration.py` |
| TASK-01..08 | `api/v1/tasks.py`, `services/task.py`, `TimestampMixin` | `test_tasks.py`, `test_defaults_and_timestamps` |
| Task status owned by executions (not client-settable; transitions in `TaskService.record_execution_status`); no delete while active | `schemas/task.py`, `services/task.py` | `test_clients_cannot_set_task_status`, `test_a_task_with_an_active_execution_cannot_be_deleted`, `test_task_service_skips_an_impossible_transition` |
| Executions persistence (results, errors, timestamps, prompt, usage metadata) | `models/execution.py`, `repositories/execution.py`, `schemas/execution.py`; migrations `0005`..`0007` | `test_db_constraints.py`, `test_repositories.py` (`test_save_result_stores_usage_metadata`) |
| Execution API | `api/v1/executions.py`, `services/execution.py` | `test_executions.py`, `test_execution_routes.py` |
| One active execution per task (race-safe) | partial unique index `uq_executions_one_active_per_task` (`0007`) + `IntegrityError` -> 409 | `test_the_database_allows_one_active_execution_per_task`, `test_simultaneous_posts_create_exactly_one_execution` |
| Atomic execution claiming | `ExecutionRepository.claim` (`UPDATE ... WHERE status='created' RETURNING`) | `test_claim_is_atomic`, `test_run_execution_skips_what_it_cannot_claim` |
| Background workers & graceful shutdown | `workers/execution.py` (`ExecutionWorkers`), `main.py` lifespan | `test_execution_pipeline.py`, `test_startup.py`, `test_end_to_end_*` |
| Outcome persistence failures (retry, never silently lost) | `workers/execution.py::save_with_retry` | `test_outcome_worker_retries_a_failed_save`, `test_an_unsaveable_outcome_is_logged_not_lost` |
| Authorization / ownership | service `get_owned` checks; 404 policy | `test_authorization.py` |
| Relationships & constraints | `models/`, FK `ondelete`, `CheckConstraint` | `test_db_constraints.py` |
| Repository / service behaviour | `repositories/`, `services/` | `test_repositories.py`, `test_services.py` |
| Transactions / rollback | service commits + `get_session` rollback | `test_failed_commit_leaves_nothing_behind`, `test_http_failure_after_flush_rolls_back` |
| Validation & error handling | Pydantic schemas, `core/error_handlers.py` | `test_api_behaviour.py` |
| Logging / request IDs | `core/logging.py`, `core/middleware.py` | `test_request_id_*`, `test_request_log_contains_request_id` |
| Pagination | `schemas/common.py`, repositories | `test_users.py`, `test_agents.py`, `test_tasks.py` |
| Config / CORS / health / OpenAPI | `core/config.py`, `main.py`, `api/v1/health.py` | `test_api_behaviour.py` |
| Migrations | `alembic/` (`0001`..`0007`: `0005` execution results/errors/timestamps, `0006` `input_prompt`, `0007` usage metadata + one-active-execution index) | `test_migrations.py` |
| Docker Compose | `Dockerfile`, `docker-compose.yml` | not run here (Docker not installed); the container command `alembic upgrade head && uvicorn ...` was run locally |
