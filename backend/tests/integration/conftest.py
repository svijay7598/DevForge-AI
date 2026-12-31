"""Integration-test provisioning.

Integration tests run against a dedicated ``devforge_test`` database so they
can never touch development data. The database is created and migrated here
rather than by a setup script, which keeps a fresh clone and a CI runner on
exactly the same path: start the stack, run pytest.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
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
    "llm_usage",
    "rag_citations",
    "rag_messages",
    "rag_conversations",
    "requirement_evidence",
    "requirements",
    "requirement_runs",
    "document_chunks",
    "document_pages",
    "document_processing_jobs",
    "documents",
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


@pytest.fixture
def document_storage(tmp_path: Path):  # type: ignore[no-untyped-def]
    """Storage rooted in a per-test temporary directory.

    Tests must never write into the real upload root: a failing test would
    leave files behind, and a passing one would make the suite's effect on
    the filesystem depend on how often it had been run.
    """
    from app.storage.local import LocalDocumentStorage

    return LocalDocumentStorage(tmp_path / "documents")


@pytest.fixture
def document_app(app, document_storage, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """The API with storage redirected and extraction run inline.

    Extraction normally happens in a taskiq worker. Rather than stand one up
    — which would make these tests depend on Redis delivery timing and turn
    assertions into sleeps — the enqueue is replaced with a direct call to
    the very same :func:`process_document` the worker runs. The code path
    under test is therefore identical; only the transport is not.
    """
    import uuid as _uuid

    from app.database.session import session_scope
    from app.storage.factory import get_document_storage
    from app.workers import document_tasks

    app.dependency_overrides[get_document_storage] = lambda: document_storage

    async def run_inline(document_id: str, job_id: str) -> None:
        async with session_scope() as session:
            await document_tasks.process_document(
                session,
                document_id=_uuid.UUID(document_id),
                job_id=_uuid.UUID(job_id),
                storage=document_storage,
            )

    monkeypatch.setattr(document_tasks.process_document_task, "kiq", run_inline, raising=True)
    yield app
    app.dependency_overrides.clear()


@pytest.fixture
async def document_client(document_app):  # type: ignore[no-untyped-def]
    from httpx import ASGITransport, AsyncClient

    transport = ASGITransport(app=document_app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
async def requirements_project(document_client):  # type: ignore[no-untyped-def]
    """An organisation with one processed SRS, ready for an extraction run.

    Shared by the requirements API tests and the worker tests, which both
    need the same starting point and must not import fixtures from each
    other to get it.
    """
    from tests.integration.helpers import create_project, register
    from tests.integration.requirement_helpers import upload

    account = await register(
        document_client, email="owner@harrier.example.com", organization_name="Harrier"
    )
    created = await create_project(document_client, account, "Payments Platform")
    await upload(document_client, account, created["id"])
    return account, created["id"]


@pytest.fixture
async def extracted_project(document_client, requirements_project):  # type: ignore[no-untyped-def]
    """A project whose requirements have already been extracted and grounded.

    The starting point for every analysis test: analysis reads an
    extraction rather than documents, so there is nothing to analyse until
    one has run.
    """
    from tests.integration.analysis_helpers import extract

    account, project_id = requirements_project
    run_id = await extract(document_client, account, project_id)
    return account, project_id, run_id
