# ADR 0003 - Deletion policy

**Status:** accepted

**Context.** The spec asks for explicit behaviour when users and agents are deleted.

**Decision.** Enforced by foreign keys (not just ORM cascades) so it holds for any client of the database:
* `agents.user_id`, `tasks.user_id` -> `ON DELETE CASCADE`: deleting an account removes everything the user owns.
* `tasks.agent_id` -> `ON DELETE SET NULL`: deleting an agent keeps the user's task history; the task simply becomes unassigned.
* ORM relationships use `passive_deletes=True` so SQLAlchemy delegates to the database instead of loading children.

**Consequences.** Account deletion is a hard delete (no soft-delete/undo in Phase 1). Executions in later
phases that must outlive an agent will need their own policy.

**Update - executions (migration 0008).**
* `executions.task_id` -> `ON DELETE CASCADE`: deleting a task removes its executions.
* `executions.agent_id` -> `ON DELETE CASCADE` (was `SET NULL` until 0008): deleting an agent removes its
  executions, history included; its tasks are kept, unassigned. Executions whose agent was deleted
  before 0008 keep `agent_id = NULL`.
* Deleting an agent (like deleting a task) is refused with `409` while one of its executions is queued
  or running, so a worker never loses the row it is running. The check and the delete are not atomic: an
  execution created at that very instant is deleted with the agent; its worker then finds nothing to
  run and skips it, and its task stays `pending`.
* If the agent is deleted while an execution for it is being created, the insert fails on the foreign
  key, nothing is written, and the request gets `404 Agent not found.`
