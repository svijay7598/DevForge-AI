"""Logging configuration.

The first test here exists because of a real bug: pairing
``structlog.stdlib.add_logger_name`` with ``PrintLoggerFactory`` raised
``AttributeError: 'PrintLogger' object has no attribute 'name'`` on *every*
log call. Because the RFC 7807 handler logs before responding, that surfaced
as empty HTTP response bodies rather than as a logging error — which is
exactly the kind of failure worth pinning down with a test.
"""

from __future__ import annotations

import json

import pytest
import structlog

from app.core.logging import configure_logging, correlation_id_var, get_logger


@pytest.fixture(autouse=True)
def _reset_structlog():  # type: ignore[no-untyped-def]
    yield
    structlog.reset_defaults()


class TestLoggingActuallyEmits:
    def test_logging_does_not_raise_after_configuration(self, capsys) -> None:  # type: ignore[no-untyped-def]
        configure_logging(level="INFO", json_logs=True)
        get_logger(__name__).warning("probe_event", detail="value")
        captured = capsys.readouterr().out
        assert "probe_event" in captured

    def test_json_mode_emits_parseable_json(self, capsys) -> None:  # type: ignore[no-untyped-def]
        configure_logging(level="INFO", json_logs=True)
        get_logger("app.test").info("structured_event", count=3)
        line = capsys.readouterr().out.strip().splitlines()[-1]
        payload = json.loads(line)
        assert payload["event"] == "structured_event"
        assert payload["count"] == 3
        assert payload["level"] == "info"
        assert payload["logger"] == "app.test"

    def test_console_mode_is_human_readable(self, capsys) -> None:  # type: ignore[no-untyped-def]
        configure_logging(level="INFO", json_logs=False)
        get_logger("app.test").info("readable_event")
        assert "readable_event" in capsys.readouterr().out


class TestCorrelationIdInLogs:
    def test_correlation_id_is_attached_when_bound(self, capsys) -> None:  # type: ignore[no-untyped-def]
        configure_logging(level="INFO", json_logs=True)
        token = correlation_id_var.set("cid-123")
        try:
            get_logger("app.test").info("with_cid")
        finally:
            correlation_id_var.reset(token)
        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["correlation_id"] == "cid-123"

    def test_correlation_id_is_omitted_when_unbound(self, capsys) -> None:  # type: ignore[no-untyped-def]
        configure_logging(level="INFO", json_logs=True)
        get_logger("app.test").info("without_cid")
        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert "correlation_id" not in payload


class TestLevelFiltering:
    def test_messages_below_the_threshold_are_dropped(self, capsys) -> None:  # type: ignore[no-untyped-def]
        configure_logging(level="WARNING", json_logs=True)
        logger = get_logger("app.test")
        logger.debug("should_not_appear")
        logger.warning("should_appear")
        out = capsys.readouterr().out
        assert "should_not_appear" not in out
        assert "should_appear" in out

    def test_unknown_level_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="Unknown log level"):
            configure_logging(level="verbose")
