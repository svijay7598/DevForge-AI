"""FastAPI application factory and lifespan.

The lifespan owns every long-lived resource: the SQLAlchemy pool and the Redis
pool today, plus the LangGraph Postgres checkpointer and the LLM model registry
from Phase 7 and Phase 10. Resources are opened once and disposed on shutdown
so reloads and container restarts do not leak connections.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.v1.health import router as health_router
from app.api.v1.router import api_router
from app.core.config import AppEnv, ConfigurationError, get_settings, validate_runtime_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.database.cache import close_redis, get_redis
from app.database.session import dispose_engine, get_engine
from app.middleware.correlation import CorrelationIdMiddleware
from app.rag.embeddings.factory import assert_embedding_dimension

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logger.info(
        "startup",
        app=settings.app_name,
        version=__version__,
        environment=settings.app_env.value,
        llm_providers=settings.configured_llm_providers(),
    )

    # Configuration problems are fatal in production and advisory in
    # development, so a new contributor is not blocked by a missing secret on
    # their first `make dev` while a real deployment cannot start unsafely.
    problems = validate_runtime_settings(settings)
    if problems:
        if settings.is_production:
            for problem in problems:
                logger.error("invalid_configuration", problem=problem)
            raise ConfigurationError(
                f"Refusing to start with {len(problems)} configuration problem(s)."
            )
        for problem in problems:
            logger.warning("configuration_warning", problem=problem)

    # Not advisory anywhere: see assert_embedding_dimension for why a
    # width mismatch has no safe degraded mode.
    assert_embedding_dimension(settings)

    # Touch both pools so a misconfiguration surfaces at boot, not on first
    # request. Failures are logged, not raised: the process should still come
    # up so /readyz can explain *which* dependency is broken.
    get_engine()
    try:
        await get_redis().ping()
    except Exception as exc:  # noqa: BLE001
        logger.warning("redis_unavailable_at_startup", error=str(exc))

    try:
        yield
    finally:
        logger.info("shutdown")
        await dispose_engine()
        await close_redis()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(
        level=settings.log_level,
        json_logs=settings.app_env is not AppEnv.DEVELOPMENT,
    )

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description="From Business Requirements to Intelligent Software.",
        openapi_url="/api/v1/openapi.json",
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        lifespan=lifespan,
    )

    app.add_middleware(CorrelationIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Correlation-ID"],
    )

    register_exception_handlers(app)

    # Probes are mounted unversioned at the root as well, because container
    # orchestrators and the nginx config expect /healthz and /readyz there.
    app.include_router(health_router)
    app.include_router(api_router, prefix="/api/v1")

    return app


app = create_app()
