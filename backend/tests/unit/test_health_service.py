"""Readiness aggregation logic — no Postgres, no Redis, no network."""

from __future__ import annotations

import pytest

from app.services import health_service as hs
from app.services.health_service import (
    ComponentHealth,
    ComponentStatus,
    ReadinessReport,
)


def _report(*pairs: tuple[str, ComponentStatus]) -> ReadinessReport:
    return ReadinessReport(components=[ComponentHealth(n, s) for n, s in pairs])


class TestReadinessAggregation:
    def test_all_ok_is_ready(self) -> None:
        report = _report(("postgres", ComponentStatus.OK), ("redis", ComponentStatus.OK))
        assert report.ready is True
        assert report.status is ComponentStatus.OK

    def test_any_down_component_makes_it_not_ready(self) -> None:
        report = _report(("postgres", ComponentStatus.OK), ("redis", ComponentStatus.DOWN))
        assert report.ready is False
        assert report.status is ComponentStatus.DOWN

    def test_degraded_without_down_reports_degraded(self) -> None:
        report = _report(("postgres", ComponentStatus.OK), ("redis", ComponentStatus.DEGRADED))
        assert report.ready is False
        assert report.status is ComponentStatus.DEGRADED

    def test_empty_report_is_vacuously_ready(self) -> None:
        assert ReadinessReport().ready is True


class TestProbesNeverRaise:
    """A probe that throws would make /readyz 500 instead of 503 — useless."""

    async def test_database_probe_reports_down_on_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _explode(*_args: object, **_kwargs: object) -> object:
            raise ConnectionRefusedError("no postgres here")

        monkeypatch.setattr(hs, "session_scope", _explode)
        result = await hs.check_database()
        assert result.status is ComponentStatus.DOWN
        assert result.detail == "ConnectionRefusedError"

    async def test_redis_probe_reports_down_on_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _explode(*_args: object, **_kwargs: object) -> object:
            raise TimeoutError("redis unreachable")

        monkeypatch.setattr(hs, "get_redis", _explode)
        result = await hs.check_redis()
        assert result.status is ComponentStatus.DOWN
        assert result.name == "redis"

    async def test_vector_probe_reports_down_on_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _explode(*_args: object, **_kwargs: object) -> object:
            raise ConnectionRefusedError("no postgres here")

        monkeypatch.setattr(hs, "session_scope", _explode)
        result = await hs.check_vector_extension()
        assert result.status is ComponentStatus.DOWN
