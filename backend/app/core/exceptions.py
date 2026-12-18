"""Application exceptions and RFC 7807 ``application/problem+json`` responses.

One error shape for the whole API. The Angular error interceptor is written
against exactly this contract, so changing it is a breaking change for the
frontend.

    {
      "type": "https://devforge.ai/problems/not-found",
      "title": "Not Found",
      "status": 404,
      "detail": "Project 42 does not exist",
      "instance": "/api/v1/projects/42",
      "correlation_id": "0f7c...",
      "errors": [...]            # only for validation failures
    }
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import correlation_id_var, get_logger

logger = get_logger(__name__)

PROBLEM_CONTENT_TYPE = "application/problem+json"
PROBLEM_BASE_URI = "https://devforge.ai/problems"


class DevForgeError(Exception):
    """Base class for every expected, user-facing application error."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    title: str = "Internal Server Error"
    problem_type: str = "internal-error"

    def __init__(self, detail: str, *, extra: dict[str, Any] | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.extra = extra or {}


class NotFoundError(DevForgeError):
    status_code = status.HTTP_404_NOT_FOUND
    title = "Not Found"
    problem_type = "not-found"


class ValidationError(DevForgeError):
    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    title = "Validation Failed"
    problem_type = "validation-failed"


class AuthenticationError(DevForgeError):
    status_code = status.HTTP_401_UNAUTHORIZED
    title = "Authentication Required"
    problem_type = "authentication-required"


class AuthorizationError(DevForgeError):
    status_code = status.HTTP_403_FORBIDDEN
    title = "Forbidden"
    problem_type = "forbidden"


class ConflictError(DevForgeError):
    status_code = status.HTTP_409_CONFLICT
    title = "Conflict"
    problem_type = "conflict"


class ServiceUnavailableError(DevForgeError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    title = "Service Unavailable"
    problem_type = "service-unavailable"


def build_problem(
    *,
    status_code: int,
    title: str,
    detail: str,
    problem_type: str,
    instance: str,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": f"{PROBLEM_BASE_URI}/{problem_type}",
        "title": title,
        "status": status_code,
        "detail": detail,
        "instance": instance,
    }
    cid = correlation_id_var.get()
    if cid:
        body["correlation_id"] = cid
    if extra:
        body.update(extra)
    return JSONResponse(status_code=status_code, content=body, media_type=PROBLEM_CONTENT_TYPE)


def register_exception_handlers(app: FastAPI) -> None:
    """Attach the handlers that guarantee a single error shape."""

    @app.exception_handler(DevForgeError)
    async def _devforge_error(request: Request, exc: DevForgeError) -> JSONResponse:
        logger.warning(
            "application_error",
            problem_type=exc.problem_type,
            status=exc.status_code,
            detail=exc.detail,
            path=request.url.path,
        )
        return build_problem(
            status_code=exc.status_code,
            title=exc.title,
            detail=exc.detail,
            problem_type=exc.problem_type,
            instance=request.url.path,
            extra=exc.extra,
        )

    @app.exception_handler(RequestValidationError)
    async def _request_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        return build_problem(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Validation Failed",
            detail="The request body or parameters failed validation.",
            problem_type="validation-failed",
            instance=request.url.path,
            extra={"errors": jsonable_encoder(exc.errors())},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return build_problem(
            status_code=exc.status_code,
            title=str(exc.detail),
            detail=str(exc.detail),
            problem_type="http-error",
            instance=request.url.path,
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        # Log the real cause, but never leak internals to the client.
        logger.exception("unhandled_exception", path=request.url.path, error=str(exc))
        return build_problem(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            title="Internal Server Error",
            detail="An unexpected error occurred. Quote the correlation_id when reporting this.",
            problem_type="internal-error",
            instance=request.url.path,
        )
