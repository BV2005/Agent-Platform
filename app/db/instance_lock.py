"""One API process per database: a PostgreSQL advisory lock held for the process's lifetime.

Executions are queued in memory and run by the process that created them, and at startup a
process cancels every execution still queued or running (``recover_interrupted``), taking them
for leftovers of a crash. That is only right when no other process is working on them, so a
second process (``uvicorn --workers N``, a second replica, a deploy that starts the new
container before the old one has stopped) must not start alongside the first: it waits for
the lock, and fails to start if the first process does not stop in time.
"""

from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

logger = logging.getLogger(__name__)

# Any fixed 64-bit number, the same in every process of this application.
INSTANCE_LOCK_KEY = 0x6167_656E_7470  # "agentp"
_LOCK_NOT_AVAILABLE = "55P03"  # PostgreSQL error code for an expired lock_timeout


class InstanceLockTimeoutError(RuntimeError):
    """Another API process holds the lock, and did not release it in time."""


class InstanceLock:
    """Hold the application's advisory lock on a dedicated connection until ``release``.

    A session-level advisory lock belongs to the connection that took it, so that connection
    is kept out of the pool for the process's lifetime. If the process dies, PostgreSQL drops
    the connection and with it the lock.
    """

    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession], *, wait_seconds: float
    ) -> None:
        self.session_factory = session_factory
        self.wait_seconds = wait_seconds
        self.connection: AsyncConnection | None = None

    async def acquire(self) -> None:
        """Take the lock, waiting up to ``wait_seconds`` for another process to release it."""
        engine = self.session_factory.kw["bind"]
        connection = await engine.connect()
        # 0 would mean "wait forever" to PostgreSQL.
        timeout_ms = max(1, round(self.wait_seconds * 1000))
        try:
            await connection.execute(text(f"SET LOCAL lock_timeout = {timeout_ms}"))
            await connection.execute(
                text("SELECT pg_advisory_lock(:key)"), {"key": INSTANCE_LOCK_KEY}
            )
            await connection.commit()  # the lock outlives the transaction; lock_timeout does not
        except DBAPIError as exc:
            await connection.close()
            if _sqlstate(exc) == _LOCK_NOT_AVAILABLE:
                raise InstanceLockTimeoutError(
                    "Another API process is running against this database (it holds the "
                    f"instance lock) and did not stop within {self.wait_seconds:g} seconds. "
                    "Run a single API process."
                ) from exc
            raise
        except BaseException:
            # E.g. cancelled after the lock was taken: discard the connection rather than
            # return it to the pool still holding the lock.
            await connection.invalidate()
            raise
        self.connection = connection

    async def release(self) -> None:
        connection, self.connection = self.connection, None
        if connection is None:
            return
        try:
            await connection.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": INSTANCE_LOCK_KEY}
            )
            await connection.commit()
        except Exception:
            # Discard the connection instead of pooling it: ending its database session is
            # what releases the lock then. Not an error for the shutdown itself.
            logger.warning("instance lock could not be released explicitly", exc_info=True)
            await connection.invalidate()
            return
        except BaseException:
            await connection.invalidate()
            raise
        await connection.close()


def _sqlstate(exc: DBAPIError) -> str | None:
    original = exc.orig
    return getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
