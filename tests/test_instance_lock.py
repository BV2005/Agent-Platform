"""The advisory lock that keeps a second API process from starting (real PostgreSQL)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.instance_lock import INSTANCE_LOCK_KEY, InstanceLock, InstanceLockTimeoutError
from tests.conftest import TEST_DATABASE_URL


async def test_a_second_process_cannot_take_the_lock_until_the_first_releases_it(
    session_factory: async_sessionmaker[AsyncSession],
):
    first = InstanceLock(session_factory, wait_seconds=1)
    second = InstanceLock(session_factory, wait_seconds=0.2)
    await first.acquire()
    try:
        with pytest.raises(InstanceLockTimeoutError, match="Run a single API process"):
            await second.acquire()
        assert second.connection is None
    finally:
        await first.release()

    await second.acquire()  # free again once the first process has stopped
    await second.release()


@pytest_asyncio.fixture
async def pooled_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Like the app's engine, a connection pool (the shared test engine has none): closing a
    connection only returns it to the pool, so only a real disconnect releases the lock."""
    engine = create_async_engine(TEST_DATABASE_URL, pool_size=1, max_overflow=0)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def test_the_lock_dies_with_its_connection(
    pooled_factory: async_sessionmaker[AsyncSession],
    session_factory: async_sessionmaker[AsyncSession],
):
    """A crashed process frees the lock: PostgreSQL drops it with the connection.

    The connection is invalidated, not closed: ``close()`` would hand a pooled connection
    back to the pool still holding the lock, and an advisory lock can be taken again by the
    session holding it, so a later acquire could pass without the lock having been freed.
    """
    crashed = InstanceLock(pooled_factory, wait_seconds=1)
    await crashed.acquire()
    assert crashed.connection is not None
    assert await _advisory_locks_held(session_factory) == 1
    await crashed.connection.invalidate()  # the database connection is lost, as in a crash

    # Checked from another engine's session, so no reused connection can hide a held lock.
    assert await _advisory_locks_held(session_factory) == 0
    restarted = InstanceLock(pooled_factory, wait_seconds=0.2)
    await restarted.acquire()
    await restarted.release()


async def test_a_released_lock_leaves_no_advisory_lock_behind(
    session_factory: async_sessionmaker[AsyncSession],
):
    lock = InstanceLock(session_factory, wait_seconds=1)
    await lock.acquire()
    await lock.release()

    assert await _advisory_locks_held(session_factory) == 0


async def _advisory_locks_held(session_factory: async_sessionmaker[AsyncSession]) -> int:
    """Instance locks held by any session on the test database, as PostgreSQL sees them.

    Advisory locks belong to one database; an API server running against the dev database
    holds the same key there, which must not count here.
    """
    async with session_factory() as session:
        held = await session.scalar(
            text(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted "
                "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
                "AND ((classid::bigint << 32) | objid::bigint) = :key"
            ),
            {"key": INSTANCE_LOCK_KEY},
        )
    return int(held or 0)
