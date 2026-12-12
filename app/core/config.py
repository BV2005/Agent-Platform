"""Environment-based application configuration."""

from __future__ import annotations

import json
import os
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_INSECURE_SECRET_MARKERS = ("change-me", "dev-only", "changeme")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    # --- application -------------------------------------------------------
    app_name: str = "AGENT_PLATFORM"
    app_version: str = "0.1.0"
    environment: Literal["development", "test", "production"] = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    # --- logging -----------------------------------------------------------
    log_level: str = "INFO"
    log_json: bool = True

    # --- database ----------------------------------------------------------
    database_url: str = "postgresql+asyncpg://agent:agent@localhost:5432/agent_platform"
    db_pool_size: int = Field(10, ge=1)
    db_max_overflow: int = Field(20, ge=0)
    db_echo: bool = False

    # --- model providers --------------------------------------------------
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    # Anthropic Console sign-in: the `ant auth login` profile used when a user chooses
    # "Console sign-in". Available only if that profile exists on the server; empty disables it.
    anthropic_console_profile: str | None = "default"
    # Encrypts each user's Sign in with ChatGPT tokens in the database (a Fernet key). Without
    # it ChatGPT sign-in is turned off; changing it means everyone signs in again.
    token_encryption_key: str | None = None
    # Sign in with ChatGPT returns the browser to http://127.0.0.1:<port>/auth/callback. A
    # listener opens on this port only while a sign-in is in progress.
    chatgpt_callback_port: int = Field(1455, ge=1024, le=65535)
    # SDK-level retries for transient failures (connection, 408/409/429/5xx), with backoff.
    provider_max_retries: int = Field(2, ge=0, le=10)
    provider_timeout_seconds: float = Field(600.0, gt=0)
    # Upper bound for one whole run, across the provider's own retries. The provider timeout
    # above applies per HTTP attempt.
    execution_time_limit_seconds: float = Field(900.0, gt=0)
    # On shutdown, runs in progress get this long to finish before they are interrupted and
    # saved as cancelled; 0 interrupts them at once. Saving outcomes then takes up to 10 more
    # seconds, so the platform's stop timeout must exceed both (see docker-compose.yml).
    shutdown_grace_seconds: float = Field(20.0, ge=0)
    # At startup, how long to wait for another API process on the same database to stop
    # (e.g. the old container during a deploy) before failing: only one may run at a time.
    instance_lock_wait_seconds: float = Field(60.0, gt=0)
    # How many executions one user may have queued or running at once; more get 429. The
    # workers are shared, so this keeps one account from filling the queue for everyone.
    max_active_executions_per_user: int = Field(5, ge=1)

    # --- security ----------------------------------------------------------
    secret_key: str = Field(min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(30, ge=1)
    # Password hashing (login, register, password change) runs on its own thread pool: this
    # many hashes at once (each Argon2 hash uses about 64 MiB), plus this many waiting; more
    # concurrent requests than that get 429 instead of piling up.
    password_hash_workers: int = Field(default_factory=lambda: min(4, os.cpu_count() or 1), ge=1)
    password_hash_max_waiting: int = Field(32, ge=0)

    # --- CORS --------------------------------------------------------------
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            if value.startswith("["):
                return json.loads(value)
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("database_url")
    @classmethod
    def _require_asyncpg(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL must use the 'postgresql+asyncpg://' scheme")
        return value

    @model_validator(mode="after")
    def _reject_placeholder_secret_in_production(self) -> Settings:
        if self.environment == "production" and any(
            marker in self.secret_key.lower() for marker in _INSECURE_SECRET_MARKERS
        ):
            raise ValueError("SECRET_KEY looks like a placeholder; set a real secret in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
