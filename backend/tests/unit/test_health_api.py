"""Health endpoints at the HTTP boundary, with dependencies stubbed out."""

from __future__ import annotations

import pytest

from app.services.health_service import ComponentHealth, ComponentStatus, ReadinessReport


class TestLiveness:
    async def test_healthz_is_200_and_never_touches_a_dependency(self, client) -> None:
        response = await client.get("/healthz")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["app"] == "DevForge AI"
        assert body["version"]
        assert body["environment"] == "development"

    async def test_healthz_echoes_a_correlation_id(self, client) -> None:
        response = await client.get("/healthz")
        assert response.headers["X-Correlation-ID"]


class TestReadiness:
    async def test_readyz_is_200_when_everything_is_up(
        self, client, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _all_ok() -> ReadinessReport:
            return ReadinessReport(
                components=[
                    ComponentHealth("postgres", ComponentStatus.OK),
                    ComponentHealth("pgvector", ComponentStatus.OK, "v0.8.7"),
                    ComponentHealth("redis", ComponentStatus.OK),
                ]
            )

        monkeypatch.setattr("app.api.v1.health.build_readiness_report", _all_ok)
        response = await client.get("/readyz")
        assert response.status_code == 200
        body = response.json()
        assert body["ready"] is True
        assert {c["name"] for c in body["components"]} == {
            "postgres",
            "pgvector",
            "redis",
        }

    async def test_readyz_is_503_when_a_dependency_is_down(
        self, client, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _redis_down() -> ReadinessReport:
            return ReadinessReport(
                components=[
                    ComponentHealth("postgres", ComponentStatus.OK),
                    ComponentHealth("redis", ComponentStatus.DOWN, "ConnectionError"),
                ]
            )

        monkeypatch.setattr("app.api.v1.health.build_readiness_report", _redis_down)
        response = await client.get("/readyz")
        assert response.status_code == 503
        body = response.json()
        assert body["ready"] is False
        assert body["status"] == "down"
        # The failing component must be identifiable — that is the whole point.
        failing = [c for c in body["components"] if c["status"] == "down"]
        assert [c["name"] for c in failing] == ["redis"]

    async def test_readyz_is_mounted_under_the_versioned_prefix_too(
        self, client, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _all_ok() -> ReadinessReport:
            return ReadinessReport(components=[ComponentHealth("postgres", ComponentStatus.OK)])

        monkeypatch.setattr("app.api.v1.health.build_readiness_report", _all_ok)
        assert (await client.get("/api/v1/readyz")).status_code == 200


class TestOpenApi:
    async def test_openapi_schema_is_served_at_the_versioned_path(self, client) -> None:
        response = await client.get("/api/v1/openapi.json")
        assert response.status_code == 200
        assert response.json()["info"]["title"] == "DevForge AI"
