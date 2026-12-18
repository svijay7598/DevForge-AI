"""Shared pytest fixtures.

The ClaimFlow project had no conftest at all and redefined fixtures per
module; this is where DevForge fixes that. Two principles:

* Unit tests must never require Postgres, Redis or a credential. The
  import-linter contracts are what make that achievable.
* Settings are always constructed with ``_env_file=None`` so a developer's
  real ``.env`` can never change a test result.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings, get_settings

BASE_ENV = {
    "APP_ENV": "development",
    "LOG_LEVEL": "WARNING",
    "DATABASE_URL": "postgresql+asyncpg://devforge:devforge@localhost:5433/devforge_test",
    "REDIS_URL": "redis://localhost:6379/1",
    "JWT_SECRET": "test-secret-not-used-in-production",
    "CORS_ORIGINS": "http://localhost:4200",
}


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Iterator[None]:
    """Settings are an lru_cache singleton; stale ones leak across tests."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def make_settings() -> object:
    """Factory for isolated Settings instances."""

    def _make(**overrides: str) -> Settings:
        values = {**BASE_ENV, **overrides}
        return Settings(_env_file=None, **values)  # type: ignore[arg-type]

    return _make


@pytest.fixture
def test_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Put the base test environment on os.environ for app construction."""
    for key, value in BASE_ENV.items():
        monkeypatch.setenv(key, value)
    # Make sure a developer's real .env cannot bleed in.
    monkeypatch.setattr("app.core.config.ENV_FILE", os.devnull, raising=False)


@pytest.fixture
async def app(test_env: None):  # type: ignore[no-untyped-def]
    from app.main import create_app

    return create_app()


@pytest.fixture
async def client(app) -> AsyncIterator[AsyncClient]:  # type: ignore[no-untyped-def]
    """HTTP client bound to the ASGI app, without binding a socket.

    Note: the lifespan is *not* run here, so unit-level API tests do not need
    Postgres or Redis. Integration tests that need real resources use the
    ``live_client`` fixture instead.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
async def live_client(app) -> AsyncIterator[AsyncClient]:  # type: ignore[no-untyped-def]
    """Client that runs the full lifespan — requires Postgres and Redis."""
    from asgi_lifespan import LifespanManager  # type: ignore[import-not-found]

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
