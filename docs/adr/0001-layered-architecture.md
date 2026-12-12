# ADR 0001 - Layered architecture (routes / services / repositories)

**Status:** accepted

**Context.** The spec requires separate API, service, repository and database layers, and that Phase 2
(agent execution) can be added without restructuring.

**Decision.** Routes only translate HTTP; services hold business rules, ownership checks and
transaction boundaries; repositories hold queries and never commit or enforce rules.
Dependencies point downward only. Services receive the authenticated `User`, not an id from the client.

**Consequences.** More files than a monolith, but each layer is testable alone (see `tests/test_repositories.py`,
`tests/test_services.py`) and Phase 2 can add services/workers without touching routes.
