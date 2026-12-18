"""End-to-end readiness against real Postgres and Redis.

Marked ``integration``: skipped unless the containers are up. These are the
tests that prove docker compose actually works, as opposed to proving our
aggregation logic works (that is covered by the unit tests).
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.integration


class TestLiveStack:
    async def test_readyz_reports_every_component_healthy(self, live_client) -> None:
        response = await live_client.get("/readyz")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ready"] is True
        by_name = {c["name"]: c for c in body["components"]}
        assert by_name["postgres"]["status"] == "ok"
        assert by_name["redis"]["status"] == "ok"
        assert by_name["pgvector"]["status"] == "ok"

    async def test_pgvector_extension_reports_a_version(self, live_client) -> None:
        body = (await live_client.get("/readyz")).json()
        pgvector = next(c for c in body["components"] if c["name"] == "pgvector")
        assert pgvector["detail"].startswith("v")

    async def test_healthz_works_against_the_live_app(self, live_client) -> None:
        assert (await live_client.get("/healthz")).status_code == 200
