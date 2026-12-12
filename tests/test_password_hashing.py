"""Password hashing is bounded and kept off the shared thread pool (no database needed)."""

from __future__ import annotations

import asyncio
import inspect
import threading

import pytest

from app.api import deps
from app.core import security
from app.core.config import get_settings
from app.core.exceptions import TooManyRequestsError


@pytest.fixture
def one_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    """One hash at a time and none waiting; a fresh pool sized for it."""
    monkeypatch.setattr(get_settings(), "password_hash_workers", 1)
    monkeypatch.setattr(get_settings(), "password_hash_max_waiting", 0)
    monkeypatch.setattr(security, "_hash_executor", None)
    monkeypatch.setattr(security, "_hash_jobs", 0)


async def test_requests_beyond_the_hashing_capacity_get_429_at_once(one_slot):
    started, release = threading.Event(), threading.Event()

    def slow_hash(password: str) -> str:
        started.set()
        release.wait(5)
        return "hashed"

    first = asyncio.create_task(security._run_hash_job(slow_hash, "pw"))
    await asyncio.to_thread(started.wait, 5)

    with pytest.raises(TooManyRequestsError) as refused:
        await security.verify_password_async("pw", None)
    assert refused.value.status_code == 429 and refused.value.headers == {"Retry-After": "5"}

    release.set()
    assert await first == "hashed"
    # The slot is free again once the thread has finished.
    assert await security.verify_password_async("wrong", security.hash_password("right")) is False


async def test_a_cancelled_request_keeps_its_slot_until_the_hash_really_ends(one_slot):
    started, release = threading.Event(), threading.Event()

    def slow_hash(password: str) -> str:
        started.set()
        release.wait(5)
        return "hashed"

    job = asyncio.create_task(security._run_hash_job(slow_hash, "pw"))
    await asyncio.to_thread(started.wait, 5)
    job.cancel()
    await asyncio.gather(job, return_exceptions=True)

    # The thread is still hashing, so the request that was cancelled still counts.
    with pytest.raises(TooManyRequestsError):
        await security.hash_password_async("pw")
    release.set()
    for _ in range(100):
        if security._hash_jobs == 0:
            break
        await asyncio.sleep(0.01)
    assert security._hash_jobs == 0


async def test_unknown_users_are_checked_against_the_dummy_hash():
    assert await security.verify_password_async("anything", None) is False
    hashed = await security.hash_password_async("s3cret-pass")
    assert await security.verify_password_async("s3cret-pass", hashed) is True


def test_every_dependency_is_async_so_requests_never_wait_for_a_pool_thread():
    # FastAPI runs plain ``def`` dependencies in the shared thread pool that password hashing
    # used to share; keeping them async means a burst of logins cannot stall other requests.
    sync = [
        name
        for name, value in vars(deps).items()
        if name.startswith("get_") and inspect.isfunction(value)
        and value.__module__ == deps.__name__ and not inspect.iscoroutinefunction(value)
    ]
    assert sync == []
