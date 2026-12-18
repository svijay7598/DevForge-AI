"""RFC 7807 error contract.

The Angular error interceptor is written against exactly this shape, so these
tests are a contract between the two halves of the stack.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI

from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    DevForgeError,
    NotFoundError,
    register_exception_handlers,
)
from app.core.logging import correlation_id_var


@pytest.fixture
def problem_app() -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/not-found")
    async def _nf() -> None:
        raise NotFoundError("Project 42 does not exist")

    @app.get("/conflict")
    async def _cf() -> None:
        raise ConflictError("Slug already taken", extra={"field": "slug"})

    @app.get("/unauthenticated")
    async def _ua() -> None:
        raise AuthenticationError("Token expired")

    @app.get("/boom")
    async def _boom() -> None:
        raise RuntimeError("database password is hunter2")

    @app.get("/validated")
    async def _validated(count: int) -> dict[str, int]:
        return {"count": count}

    return app


async def _get(app: FastAPI, path: str, **kwargs: object):
    from httpx import ASGITransport, AsyncClient

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path, **kwargs)  # type: ignore[arg-type]


class TestProblemShape:
    async def test_not_found_has_every_required_member(self, problem_app: FastAPI) -> None:
        response = await _get(problem_app, "/not-found")
        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/problem+json")
        body = response.json()
        assert body["type"] == "https://devforge.ai/problems/not-found"
        assert body["title"] == "Not Found"
        assert body["status"] == 404
        assert body["detail"] == "Project 42 does not exist"
        assert body["instance"] == "/not-found"

    async def test_extra_fields_are_merged(self, problem_app: FastAPI) -> None:
        body = (await _get(problem_app, "/conflict")).json()
        assert body["status"] == 409
        assert body["field"] == "slug"

    async def test_auth_error_maps_to_401(self, problem_app: FastAPI) -> None:
        assert (await _get(problem_app, "/unauthenticated")).status_code == 401

    async def test_request_validation_returns_errors_array(self, problem_app: FastAPI) -> None:
        response = await _get(problem_app, "/validated", params={"count": "not-a-number"})
        assert response.status_code == 422
        body = response.json()
        assert body["type"].endswith("/validation-failed")
        assert isinstance(body["errors"], list)
        assert body["errors"]


class TestInternalErrorsDoNotLeak:
    async def test_exception_message_is_not_returned_to_the_client(
        self, problem_app: FastAPI
    ) -> None:
        response = await _get(problem_app, "/boom")
        assert response.status_code == 500
        assert "hunter2" not in response.text
        assert response.json()["detail"].startswith("An unexpected error occurred")


class TestCorrelationId:
    async def test_correlation_id_is_included_when_bound(self, problem_app: FastAPI) -> None:
        token = correlation_id_var.set("abc123")
        try:
            body = (await _get(problem_app, "/not-found")).json()
        finally:
            correlation_id_var.reset(token)
        assert body["correlation_id"] == "abc123"

    async def test_correlation_id_is_absent_when_unbound(self, problem_app: FastAPI) -> None:
        body = (await _get(problem_app, "/not-found")).json()
        assert "correlation_id" not in body


class TestExceptionHierarchy:
    def test_all_application_errors_share_a_base(self) -> None:
        for exc in (NotFoundError, ConflictError, AuthenticationError):
            assert issubclass(exc, DevForgeError)

    def test_each_error_declares_a_distinct_problem_type(self) -> None:
        types = {
            NotFoundError.problem_type,
            ConflictError.problem_type,
            AuthenticationError.problem_type,
        }
        assert len(types) == 3
