"""Liveness and readiness endpoints.

``/healthz``  — is the process alive? Never touches a dependency, so an
                orchestrator does not kill a pod because Postgres blipped.
``/readyz``   — should this instance receive traffic? Checks every hard
                dependency and returns 503 when any is down.
"""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from app import __version__
from app.core.config import get_settings
from app.schemas.health import (
    ComponentHealthSchema,
    LivenessResponse,
    ReadinessResponse,
)
from app.services.health_service import build_readiness_report

router = APIRouter(tags=["health"])


@router.get("/healthz", response_model=LivenessResponse, summary="Liveness probe")
async def healthz() -> LivenessResponse:
    settings = get_settings()
    return LivenessResponse(
        status="ok",
        app=settings.app_name,
        version=__version__,
        environment=settings.app_env.value,
    )


@router.get("/readyz", response_model=ReadinessResponse, summary="Readiness probe")
async def readyz(response: Response) -> ReadinessResponse:
    report = await build_readiness_report()
    if not report.ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(
        status=report.status.value,
        ready=report.ready,
        components=[
            ComponentHealthSchema(name=c.name, status=c.status.value, detail=c.detail)
            for c in report.components
        ],
    )
