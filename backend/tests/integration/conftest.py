"""Integration-test provisioning.

Integration tests run against a dedicated ``devforge_test`` database so they
can never touch development data. The database is created and migrated here
rather than by a setup script, which keeps a fresh clone and a CI runner on
exactly the same path: start the stack, run pytest.
"""

from __future__ import annotations

from collections.abc import Iterator
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from tests.conftest import BASE_ENV

TEST_DB_URL = BASE_ENV["DATABASE_URL"]


def _sync_url(async_url: str) -> str:
    return async_url.replace("+asyncpg", "")


def _url_with_database(url: str, database: str) -> str:
    parts = urlparse(url)
    return urlunparse(parts._replace(path=f"/{database}"))


def _database_name(url: str) -> str:
    return urlparse(url).path.lstrip("/")


@pytest.fixture(scope="session", autouse=True)
def provision_test_database() -> Iterator[None]:
    """Create and migrate the test database once per session."""
    sync_url = _sync_url(TEST_DB_URL)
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
