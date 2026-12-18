"""Redis connection management.

Redis backs three things across the platform: the arq job queue, the LLM
registry/circuit-breaker shared state, and the buffered ``llm_usage`` writes.
Phase 1 only needs the connection and its health probe.
"""

from __future__ import annotations

from redis.asyncio import ConnectionPool, Redis

from app.core.config import get_settings

_pool: ConnectionPool | None = None


def get_redis() -> Redis:
    global _pool
    if _pool is None:
        settings = get_settings()
        _pool = ConnectionPool.from_url(
            settings.redis_url,
            decode_responses=True,
            max_connections=20,
            health_check_interval=30,
        )
    return Redis(connection_pool=_pool)


async def close_redis() -> None:
    global _pool
    if _pool is not None:
        await _pool.disconnect()
    _pool = None
