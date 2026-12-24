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

from redis.asyncio.maint_notifications import MaintNotificationsConfig
from taskiq_redis import ListQueueBroker, RedisAsyncResultBackend

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_settings = get_settings()

result_backend: RedisAsyncResultBackend[Any] = RedisAsyncResultBackend(
    redis_url=_settings.redis_url,
    result_ex_time=3600,
)

# ``ListQueueBroker.listen`` consumes with ``BRPOP key`` and no timeout, which
# is meant to block until a task arrives. Two redis-py 8.x defaults turn that
# into a crash loop:
#
#   * ``MaintNotificationsConfig`` is ``enabled="auto"`` and injects
#     ``socket_timeout=5``. That is a Redis Enterprise push-notification
#     feature; Redis OSS never sends those messages, so it buys us nothing
#     here while capping every read at five seconds.
#   * ``redis.exceptions.TimeoutError`` subclasses ``RedisError``, *not*
#     ``ConnectionError`` -- and ``listen`` only catches ``ConnectionError``.
#
# So an idle queue raised an uncaught TimeoutError every five seconds, killed
# the worker process, and taskiq restarted it. Any task already in flight died
# with it, and because BRPOP had already removed the message from the list,
# that task was lost silently. Documents sat at ``pending`` forever.
#
# ``socket_timeout=None`` restores the blocking read BRPOP expects.
# ``socket_keepalive=True`` keeps a genuinely dead peer detectable at the TCP
# layer, which is what the timeout was incidentally providing.
broker = ListQueueBroker(
    url=_settings.redis_url,
    socket_timeout=None,
    socket_keepalive=True,
    maint_notifications_config=MaintNotificationsConfig(enabled=False),
).with_result_backend(result_backend)


@broker.task(task_name="health.ping")
async def ping() -> str:
    """Smoke-test task: proves the broker round-trips through Redis."""
    logger.info("worker_ping")
    return "pong"
