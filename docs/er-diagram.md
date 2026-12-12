# Database ER diagram

```mermaid
erDiagram
    USERS ||--o{ AGENTS : "owns (ON DELETE CASCADE)"
    USERS ||--o{ TASKS  : "owns (ON DELETE CASCADE)"
    AGENTS |o--o{ TASKS : "optional link (ON DELETE SET NULL)"
    TASKS ||--o{ EXECUTIONS : "runs (ON DELETE CASCADE)"
    AGENTS |o--o{ EXECUTIONS : "runs with (ON DELETE CASCADE)"

    USERS {
        int id PK
        string email UK "lower-cased, unique"
        string hashed_password "argon2id"
        string full_name "nullable"
        int token_version "bumped on password change"
        timestamptz created_at
        timestamptz updated_at
    }
    AGENTS {
        int id PK
        int user_id FK
        string name
        text description "nullable"
        string provider
        string model
        text system_prompt "nullable"
        jsonb config "runtime parameters"
        timestamptz created_at
        timestamptz updated_at
    }
    TASKS {
        int id PK
        int user_id FK
        int agent_id FK "nullable"
        string name
        text description "nullable"
        string status "CHECK in pending, in_progress, completed, failed, cancelled"
        timestamptz created_at
        timestamptz updated_at
    }
    EXECUTIONS {
        int execution_id PK
        int task_id FK
        int agent_id FK "nullable"
        jsonb agent_config "snapshot of agent config"
        text input_prompt "the prompt this run executes"
        string status "CHECK in created, running, completed, failed, cancelled"
        jsonb execution_context "nullable, conversation history"
        text final_output "nullable, set when completed"
        jsonb error "nullable, structured ExecutionError when failed"
        int input_tokens "nullable, usage"
        int output_tokens "nullable, usage"
        string stop_reason "nullable"
        string response_model "nullable, model version that answered"
        string provider_request_id "nullable"
        timestamptz started_at "nullable"
        timestamptz completed_at "nullable"
        timestamptz created_at
        timestamptz updated_at
    }
    MODEL_CATALOG {
        string provider_name PK
        string model_name PK
        jsonb model_info "capabilities & parameter limits"
    }
    REVOKED_TOKENS {
        string jti PK
        timestamptz expires_at "indexed, purged after expiry"
        timestamptz revoked_at
    }
```

`full_name`, `token_version`, `agents.config`, `revoked_tokens`, `model_catalog`, and `executions` extend the initial minimal schema for profile updates (USER-02), password-change invalidation (AUTH-08), runtime configuration parameters, logout (AUTH-07), model capability validation, and execution tracking. Migrations `0005`-`0007` added the execution
result, error, lifecycle-timestamp, `input_prompt` and usage columns, and the partial unique index
`uq_executions_one_active_per_task` (`task_id` where `status IN ('created', 'running')`).

## Deletion policy

| Action | Effect |
|---|---|
| Delete user | Their agents **and** tasks (plus those tasks' executions) are deleted (database cascade). |
| Delete agent | Refused (`409`) while one of its executions is queued or running. Otherwise the agent and its executions are deleted; its tasks are **kept** and their `agent_id` becomes `NULL`. |
| Delete task | That task and its executions are deleted (database cascade). Refused with `409` while the task has a `created`/`running` execution. |
