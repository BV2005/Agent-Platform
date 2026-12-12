# ADR 0004 - Async SQLAlchemy 2, services own the transaction

**Status:** accepted

**Decision.**
* SQLAlchemy 2.x `AsyncSession` + `asyncpg`; Alembic (async env) for schema changes.
* One session per request (`get_session`). **Services call `commit()`**; repositories only `flush()`.
  If an exception escapes, `get_session` rolls back, so a failed request never persists partial work.
  (Committing inside the dependency's teardown was rejected: its timing relative to the response differs across FastAPI versions, and the service layer is the right owner of business transactions.)
* `expire_on_commit=False` so returned objects remain readable for serialisation.
* Relationships are `lazy="raise"`: async code must eagerly load (`selectinload`) - accidental lazy loads fail loudly instead of with `MissingGreenlet`.
* Timestamps are set by the ORM (`default`/`onupdate`) with `server_default=now()` as a backstop for raw SQL.
* Unique-email races are resolved by catching `IntegrityError` -> `409`, in addition to the friendly pre-check.

**Consequences.** Predictable transaction boundaries; tests can assert rollback behaviour directly.
