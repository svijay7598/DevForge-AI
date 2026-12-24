"""Shared pytest fixtures.

The ClaimFlow project had no conftest at all and redefined fixtures per
module; this is where DevForge fixes that. Two principles:

* Unit tests must never require Postgres, Redis or a credential. The
  import-linter contracts are what make that achievable.
* A developer's real repo-root ``.env`` must never be able to change a test
  result. See :func:`_test_environment` for how that is guaranteed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings, get_settings

BASE_ENV = {
    "APP_ENV": "development",
    "LOG_LEVEL": "WARNING",
    "DATABASE_URL": "postgresql+asyncpg://devforge:devforge@localhost:5433/devforge_test",
    "REDIS_URL": "redis://localhost:6379/1",
    "JWT_SECRET": "test-secret-not-used-in-production-32b+",
    "CORS_ORIGINS": "http://localhost:4200",
    # Pinned rather than left to the default. The default happens to be
    # `deterministic` today, so this changes nothing — but the suite must
    # never reach a billed API because someone exported EMBEDDING_BACKEND in
    # their shell, and "it works because of a default" is not isolation.
    "EMBEDDING_BACKEND": "deterministic",
}

# Keys a developer may legitimately have in their real .env or shell which
# would otherwise change what the application under test believes about
# itself (for example which LLM providers are configured).
LEAKY_ENV_KEYS = (
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "DEVFORGE_MASTER_KEY",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
)


@pytest.fixture(scope="session", autouse=True)
def _test_environment() -> Iterator[None]:
    """Pin the process environment for the whole test session.

    This is session-scoped and autouse on purpose. ``Settings`` is an
    ``lru_cache`` singleton, so whichever fixture touches it *first* decides
    what the whole test sees — and an autouse fixture in a nested conftest
    (such as the integration truncate fixture) runs before any fixture the
    test asked for by name. Setting the environment per-test was therefore a
    race we kept losing: settings got cached from the real ``.env`` before
    ``test_env`` ever ran.

    Two things are pinned:

    1. ``os.environ`` gets the base test configuration.
    2. ``Settings.model_config['env_file']`` is set to ``None``. Patching the
       module-level ``ENV_FILE`` constant does nothing, because
       ``SettingsConfigDict`` captured its value at class-definition time —
       this mutates the thing pydantic-settings actually reads.
    """
    monkeypatch = pytest.MonkeyPatch()
    try:
        for key, value in BASE_ENV.items():
            monkeypatch.setenv(key, value)
        for key in LEAKY_ENV_KEYS:
            monkeypatch.delenv(key, raising=False)
        monkeypatch.setitem(Settings.model_config, "env_file", None)  # type: ignore[typeddict-item]
        get_settings.cache_clear()
        yield
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _clear_settings_cache(_test_environment: None) -> Iterator[None]:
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
def test_env(_test_environment: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """Per-test handle on the base environment.

    The values are already in place from :func:`_test_environment`; re-setting
    them here gives a test a monkeypatch object scoped to it, so a test that
    wants to override one key can do so without leaking into the next.
    """
    for key, value in BASE_ENV.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()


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
