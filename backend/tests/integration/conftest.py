"""Integration-test provisioning.

Integration tests run against a dedicated ``devforge_test`` database so they
can never touch development data. The database is created and migrated here
rather than by a setup script, which keeps a fresh clone and a CI runner on
exactly the same path: start the stack, run pytest.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from tests.conftest import BASE_ENV

TEST_DB_URL = BASE_ENV["DATABASE_URL"]

# Child tables first is not required under CASCADE, but listing them keeps the
# statement readable and makes an accidental omission obvious in review.
TENANT_TABLES = (
    "audit_logs",
    "refresh_tokens",
    "project_settings",
    "project_members",
    "projects",
    "organization_members",
    "organizations",
    "users",
)


def _sync_url(async_url: str) -> str:
    return async_url.replace("+asyncpg", "")


def _url_with_database(url: str, database: str) -> str:
    parts = urlparse(url)
    return urlunparse(parts._replace(path=f"/{database}"))


def _database_name(url: str) -> str:
    return urlparse(url).path.lstrip("/")


@pytest.fixture(scope="session")
def test_database_url(_test_environment: None) -> str:
    """Sync URL of the test database.

    Depends on ``_test_environment`` so that the session environment is pinned
    before anything here can cause ``Settings`` to be built.
    """
    return _sync_url(TEST_DB_URL)


@pytest.fixture(scope="session", autouse=True)
def provision_test_database(test_database_url: str) -> Iterator[None]:
    """Create and migrate the test database once per session."""
    sync_url = test_database_url
    target_db = _database_name(sync_url)
    # 'postgres' always exists and is never the target, so it is a safe
    # maintenance connection for CREATE DATABASE.
    maintenance_url = _url_with_database(sync_url, "postgres")

    try:
        with psycopg.connect(maintenance_url, autocommit=True) as conn:
            exists = conn.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (target_db,)
            ).fetchone()
            if not exists:
                # Identifier cannot be parameterised; target_db comes from our
                # own test configuration, never from user input.
                conn.execute(f'CREATE DATABASE "{target_db}"')
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres is not reachable for integration tests: {exc}")

    with psycopg.connect(sync_url, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")

    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", sync_url)
    command.upgrade(alembic_cfg, "head")

    yield


@pytest.fixture(autouse=True)
def clean_tenant_tables(provision_test_database: None, test_database_url: str) -> None:
    """Truncate tenant data between tests.

    Each test builds the accounts it needs, so leftover rows from a previous
    test would make failures order-dependent and hard to read.

    This deliberately uses a short-lived *synchronous* psycopg connection
    rather than the application's async engine. Two reasons: it cannot
    instantiate ``Settings`` and so cannot win the caching race described in
    the root conftest, and it never puts a pooled connection on a per-test
    event loop that is about to be closed.
    """
    statement = f"TRUNCATE {', '.join(TENANT_TABLES)} RESTART IDENTITY CASCADE"
    with psycopg.connect(test_database_url, autocommit=True) as conn:
        conn.execute(statement)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
async def _dispose_engine_between_tests() -> AsyncIterator[None]:
    """Drop the process-wide async engine after every integration test.

    ``asyncio_default_fixture_loop_scope`` is ``function``, so a pool left
    holding connections bound to a finished event loop would fail the next
    test in a way that looks nothing like its real cause.
    """
    yield
    from app.database.session import dispose_engine

    await dispose_engine()
