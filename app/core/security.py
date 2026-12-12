"""Password hashing and JWT helpers (no database access here)."""

from __future__ import annotations

import asyncio
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, TypeVar

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError, TooManyRequestsError

T = TypeVar("T")

_hasher = PasswordHasher()  # Argon2id with library defaults (64 MiB, 3 passes, 4 lanes)


# --------------------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, password)
    except (VerificationError, InvalidHashError):
        return False


def password_needs_rehash(hashed: str) -> bool:
    return _hasher.check_needs_rehash(hashed)


@lru_cache
def dummy_hash() -> str:
    """Hash verified when the e-mail is unknown, so login timing doesn't reveal valid accounts."""
    return hash_password("not-a-real-password")


def _verify_or_dummy(password: str, hashed: str | None) -> bool:
    # The dummy hash is built here, in the hashing thread, never on the event loop.
    return verify_password(password, hashed if hashed is not None else dummy_hash())


# Argon2 is deliberately slow and memory-hungry, so hashing runs on its own small thread pool:
# at most ``password_hash_workers`` hashes at once (bounded CPU and memory), however many
# requests arrive, and never on Starlette's shared pool that other requests need. Up to
# ``password_hash_max_waiting`` more wait their turn; beyond that, requests get 429 at once
# instead of queueing without limit.
_hash_executor: ThreadPoolExecutor | None = None
_hash_jobs_lock = threading.Lock()
_hash_jobs = 0  # running + waiting; changed from worker threads too, hence the lock


def _hash_pool() -> ThreadPoolExecutor:
    global _hash_executor
    if _hash_executor is None:
        _hash_executor = ThreadPoolExecutor(
            max_workers=get_settings().password_hash_workers, thread_name_prefix="password-hash"
        )
    return _hash_executor


def _job_finished(_: object) -> None:
    global _hash_jobs
    with _hash_jobs_lock:
        _hash_jobs -= 1


async def _run_hash_job(fn: Callable[..., T], *args: Any) -> T:
    global _hash_jobs
    settings = get_settings()
    with _hash_jobs_lock:
        if _hash_jobs >= settings.password_hash_workers + settings.password_hash_max_waiting:
            raise TooManyRequestsError(
                "Too many sign-in requests right now. Try again in a few seconds.",
                headers={"Retry-After": "5"},
            )
        _hash_jobs += 1
    try:
        future = _hash_pool().submit(fn, *args)
    except BaseException:
        _job_finished(None)
        raise
    # Counted until the thread really finishes, even if this request is cancelled meanwhile.
    future.add_done_callback(_job_finished)
    return await asyncio.wrap_future(future)


async def hash_password_async(password: str) -> str:
    return await _run_hash_job(hash_password, password)


async def verify_password_async(password: str, hashed: str | None) -> bool:
    """Verify ``password``; with ``hashed=None`` (unknown user) verify against the dummy hash."""
    return await _run_hash_job(_verify_or_dummy, password, hashed)


# --------------------------------------------------------------------------- JWT
@dataclass(frozen=True)
class IssuedToken:
    token: str
    jti: str
    expires_at: datetime
    expires_in: int  # seconds


@dataclass(frozen=True)
class TokenClaims:
    user_id: int
    jti: str
    token_version: int
    expires_at: datetime


def create_access_token(user_id: int, token_version: int) -> IssuedToken:
    settings = get_settings()
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=settings.access_token_expire_minutes)
    jti = uuid.uuid4().hex
    token = jwt.encode(
        {
            "sub": str(user_id),
            "jti": jti,
            "tv": token_version,
            "iat": now,
            "exp": expires_at,
        },
        settings.secret_key,
        algorithm=settings.jwt_algorithm,
    )
    return IssuedToken(
        token=token,
        jti=jti,
        expires_at=expires_at,
        expires_in=settings.access_token_expire_minutes * 60,
    )


def decode_access_token(token: str) -> TokenClaims:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "iat", "sub", "jti"]},
        )
        return TokenClaims(
            user_id=int(payload["sub"]),
            jti=str(payload["jti"]),
            token_version=int(payload.get("tv", 0)),
            expires_at=datetime.fromtimestamp(payload["exp"], UTC),
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Token has expired.") from exc
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise AuthenticationError("Invalid authentication token.") from exc
