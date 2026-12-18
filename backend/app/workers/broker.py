"""Background task broker.

Redis-backed and asyncio-native, so workers share the same async session and
HTTP client style as the API rather than needing a second, synchronous
execution model.

Phase 1 registers only a health task, which is enough to prove the worker is
wired up and consuming. Document processing (Phase 3), embedding generation
(Phase 4) and the buffered ``llm_usage`` flush (Phase 10) attach here.
"""

from __future__ import annotations

from typing import Any

from taskiq_redis import ListQueueBroker, RedisAsyncResultBackend

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_settings = get_settings()

result_backend: RedisAsyncResultBackend[Any] = RedisAsyncResultBackend(
    redis_url=_settings.redis_url,
    result_ex_time=3600,
)

broker = ListQueueBroker(url=_settings.redis_url).with_result_backend(result_backend)


@broker.task(task_name="health.ping")
async def ping() -> str:
    """Smoke-test task: proves the broker round-trips through Redis."""
    logger.info("worker_ping")
    return "pong"
