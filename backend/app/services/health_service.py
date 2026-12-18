"""Readiness checks for the platform's hard dependencies.

Deliberately reports *per-dependency* status rather than a single boolean, so
the dashboard can show which component is degraded — and so the Phase 1
verification step can prove the card is live by stopping Redis and watching it
change, rather than trusting a hardcoded value.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from sqlalchemy import text

from app.core.logging import get_logger
from app.database.cache import get_redis
from app.database.session import session_scope

logger = get_logger(__name__)

REQUIRED_EXTENSION = "vector"


class ComponentStatus(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    DOWN = "down"


@dataclass(slots=True)
class ComponentHealth:
    name: str
    status: ComponentStatus
    detail: str | None = None


@dataclass(slots=True)
class ReadinessReport:
    components: list[ComponentHealth] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return all(c.status is ComponentStatus.OK for c in self.components)

    @property
    def status(self) -> ComponentStatus:
        if self.ready:
            return ComponentStatus.OK
        if any(c.status is ComponentStatus.DOWN for c in self.components):
            return ComponentStatus.DOWN
        return ComponentStatus.DEGRADED


async def check_database() -> ComponentHealth:
    try:
        async with session_scope() as session:
            await session.execute(text("SELECT 1"))
        return ComponentHealth(name="postgres", status=ComponentStatus.OK)
    except Exception as exc:  # noqa: BLE001 - report, never crash the probe
        logger.warning("health_postgres_failed", error=str(exc))
        return ComponentHealth(
            name="postgres", status=ComponentStatus.DOWN, detail=type(exc).__name__
        )


async def check_vector_extension() -> ComponentHealth:
    """pgvector must be installed or the entire RAG layer is dead on arrival."""
    try:
        async with session_scope() as session:
            result = await session.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = :name"),
                {"name": REQUIRED_EXTENSION},
            )
            version = result.scalar_one_or_none()
        if version is None:
            return ComponentHealth(
                name="pgvector",
                status=ComponentStatus.DOWN,
                detail="extension 'vector' is not installed",
            )
        return ComponentHealth(name="pgvector", status=ComponentStatus.OK, detail=f"v{version}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("health_pgvector_failed", error=str(exc))
        return ComponentHealth(
            name="pgvector", status=ComponentStatus.DOWN, detail=type(exc).__name__
        )


async def check_redis() -> ComponentHealth:
    try:
        client = get_redis()
        await client.ping()
        return ComponentHealth(name="redis", status=ComponentStatus.OK)
    except Exception as exc:  # noqa: BLE001
        logger.warning("health_redis_failed", error=str(exc))
        return ComponentHealth(name="redis", status=ComponentStatus.DOWN, detail=type(exc).__name__)


async def build_readiness_report() -> ReadinessReport:
    return ReadinessReport(
        components=[
            await check_database(),
            await check_vector_extension(),
            await check_redis(),
        ]
    )
