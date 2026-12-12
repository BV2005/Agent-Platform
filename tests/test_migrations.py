"""Alembic migrations apply cleanly, roll back, and match the ORM models."""

from __future__ import annotations

import asyncio
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401
from alembic import command
from app.db.base import Base
from tests.conftest import TEST_DATABASE_URL, create_database_if_missing

ROOT = Path(__file__).resolve().parent.parent
SCRATCH_URL = make_url(TEST_DATABASE_URL).set(database="agent_platform_migration_test")
SCRATCH = SCRATCH_URL.render_as_string(hide_password=False)


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", SCRATCH.replace("%", "%%"))
    cfg.attributes["skip_logging_config"] = True
    return cfg


async def _inspect():
    engine = create_async_engine(SCRATCH, poolclass=NullPool)
    async with engine.connect() as conn:

        def work(sync_conn):
            names = set(inspect(sync_conn).get_table_names())
            diff = compare_metadata(
                MigrationContext.configure(sync_conn, opts={"compare_type": True}), Base.metadata
            )
            return names, diff

        result = await conn.run_sync(work)
    await engine.dispose()
    return result


def test_upgrade_matches_models_and_downgrade_is_clean():
    asyncio.run(create_database_if_missing(SCRATCH))
    cfg = _config()
    command.downgrade(cfg, "base")  # start from a known state if a previous run left tables behind
    command.upgrade(cfg, "head")

    tables, diff = asyncio.run(_inspect())
    expected_tables = {
        "users",
        "agents",
        "tasks",
        "model_catalog",
        "executions",
        "revoked_tokens",
        "alembic_version",
    }
    assert expected_tables <= tables
    assert diff == [], f"models and migrations have drifted: {diff}"

    command.downgrade(cfg, "base")
    tables, _ = asyncio.run(_inspect())
    assert tables <= {"alembic_version"}
