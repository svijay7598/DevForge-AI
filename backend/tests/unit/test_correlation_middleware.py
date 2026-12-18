"""Correlation-id propagation."""

from __future__ import annotations

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.logging import correlation_id_var
from app.middleware.correlation import HEADER_NAME, CorrelationIdMiddleware


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(CorrelationIdMiddleware)

    @app.get("/echo")
    async def _echo() -> dict[str, str | None]:
        return {"bound": correlation_id_var.get()}

    return app


async def _get(path: str, headers: dict[str, str] | None = None):
    transport = ASGITransport(app=_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path, headers=headers)


class TestCorrelationIdMiddleware:
    async def test_generates_an_id_when_none_supplied(self) -> None:
        response = await _get("/echo")
        assert response.headers[HEADER_NAME]
        assert response.json()["bound"] == response.headers[HEADER_NAME]

    async def test_honours_an_inbound_id(self) -> None:
        response = await _get("/echo", headers={HEADER_NAME: "trace-me-42"})
        assert response.headers[HEADER_NAME] == "trace-me-42"
        assert response.json()["bound"] == "trace-me-42"

    async def test_ids_differ_between_requests(self) -> None:
        first = (await _get("/echo")).headers[HEADER_NAME]
        second = (await _get("/echo")).headers[HEADER_NAME]
        assert first != second

    async def test_context_var_is_reset_after_the_request(self) -> None:
        await _get("/echo")
        assert correlation_id_var.get() is None
