"""Structured logging.

JSON in production so log aggregators can parse it; human-readable in
development. Every log line carries the request's ``correlation_id`` via a
context variable, which is also what the RFC 7807 error body returns to the
browser — so a user can quote one id and we can find the exact request.

Processor choice matters: these are structlog-native processors paired with
``PrintLoggerFactory``. Mixing in ``structlog.stdlib.*`` processors here would
raise ``AttributeError`` at the first log call, because a ``PrintLogger`` has
no ``.name`` and is not a stdlib ``Logger``. A regression test covers this.

Never log credentials, raw document content, or personal data.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import MutableMapping
from contextvars import ContextVar
from typing import Any

import structlog

correlation_id_var: ContextVar[str | None] = ContextVar("correlation_id", default=None)

_VALID_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


def _add_correlation_id(
    _logger: Any, _method_name: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    cid = correlation_id_var.get()
    if cid:
        event_dict["correlation_id"] = cid
    return event_dict


def configure_logging(*, level: str = "INFO", json_logs: bool = False) -> None:
    """Configure structlog. Safe to call more than once."""
    level_name = level.upper()
    if level_name not in _VALID_LEVELS:
        raise ValueError(f"Unknown log level {level!r}")

    renderer: Any = (
        structlog.processors.JSONRenderer()
        if json_logs
        else structlog.dev.ConsoleRenderer(colors=False)
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            _add_correlation_id,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.UnicodeDecoder(),
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelNamesMapping()[level_name]
        ),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=True,
    )

    # Keep third-party stdlib loggers quiet; they are not routed through
    # structlog and would otherwise interleave unstructured noise.
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=level_name)
    for noisy in ("uvicorn.access", "sqlalchemy.engine.Engine", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str | None = None) -> Any:
    """Return a bound logger tagged with its module name."""
    logger = structlog.get_logger()
    return logger.bind(logger=name) if name else logger
