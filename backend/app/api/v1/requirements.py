"""Requirement intelligence endpoints.

Thin, like the rest of the API layer: validate, delegate, serialise. The one
thing decided here is *which extractor the service gets* — the service
cannot import the agent layer, so the wiring happens at this edge.

Starting a run returns immediately with the run row. The work happens in a
worker, and the client polls the run. A failure to reach the broker is
reported as ``queued: false`` rather than as an error, because the run was
genuinely recorded and a user watching a spinner forever is worse than one
told plainly that the job did not get picked up.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import (
    AuthContextDep,
    CorrelationIdDep,
    RequirementExtractorDep,
    SessionDep,
)
from app.core.logging import get_logger
from app.models.enums import RequirementKind, RequirementStatus
from app.schemas.requirements import (
    EditRequest,
    RequirementListResponse,
    RequirementResponse,
    ReviewRequest,
    RunListResponse,
    RunResponse,
    StartRunResponse,
)
from app.services.requirements_service import RequirementsService
from app.workers.requirement_tasks import extract_requirements_task

logger = get_logger(__name__)

router = APIRouter(prefix="/projects/{project_id}/requirements", tags=["requirements"])
#: Requirements and runs addressed by their own id, so a client holding one
#: does not have to remember which project it belongs to.
item_router = APIRouter(prefix="/requirements", tags=["requirements"])


def _service(
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    extractor: RequirementExtractorDep,
) -> RequirementsService:
    return RequirementsService(
        session,
        context,
        extractor=extractor,
        correlation_id=correlation_id,
    )


@router.post(
    "/runs",
    response_model=StartRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start an extraction run",
)
async def start_run(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    extractor: RequirementExtractorDep,
) -> StartRunResponse:
    service = _service(session, context, correlation_id, extractor)
    run = await service.start_run(project_id)
    await session.commit()
    await session.refresh(run)

    queued = True
    try:
        await extract_requirements_task.kiq(str(run.id))
    except Exception:  # noqa: BLE001 - a broker outage must not lose the run
        # The run row is already committed, so it is recoverable: an
        # operator can requeue it. Failing the request here would hide a
        # record that exists.
        logger.exception("requirements.enqueue_failed", run_id=str(run.id))
        queued = False

    return StartRunResponse(run=RunResponse.model_validate(run), queued=queued)


@router.get("/runs", response_model=RunListResponse, summary="List extraction runs")
async def list_runs(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    extractor: RequirementExtractorDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> RunListResponse:
    service = _service(session, context, correlation_id, extractor)
    runs = await service.list_runs(project_id, limit=limit)
    return RunListResponse(items=[RunResponse.model_validate(run) for run in runs])


@router.get("", response_model=RequirementListResponse, summary="List requirements")
async def list_requirements(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    extractor: RequirementExtractorDep,
    requirement_status: Annotated[RequirementStatus | None, Query(alias="status")] = None,
    kind: RequirementKind | None = None,
    run_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RequirementListResponse:
    service = _service(session, context, correlation_id, extractor)
    items, total, counts = await service.list_requirements(
        project_id,
        status=requirement_status,
        kind=kind,
        run_id=run_id,
        limit=limit,
        offset=offset,
    )
    return RequirementListResponse(
        items=[RequirementResponse.model_validate(item) for item in items],
        total=total,
        counts=counts,
    )


@item_router.get(
    "/runs/{run_id}",
    response_model=RunResponse,
    summary="Read one extraction run",
)
async def get_run(
    run_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    extractor: RequirementExtractorDep,
) -> RunResponse:
    service = _service(session, context, correlation_id, extractor)
    return RunResponse.model_validate(await service.get_run(run_id))


@item_router.get(
    "/{requirement_id}",
    response_model=RequirementResponse,
    summary="Read one requirement and its evidence",
)
async def get_requirement(
    requirement_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    extractor: RequirementExtractorDep,
) -> RequirementResponse:
    service = _service(session, context, correlation_id, extractor)
    return RequirementResponse.model_validate(await service.get_requirement(requirement_id))


@item_router.post(
    "/{requirement_id}/approve",
    response_model=RequirementResponse,
    summary="Approve a requirement",
)
async def approve(
    requirement_id: uuid.UUID,
    payload: ReviewRequest,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    extractor: RequirementExtractorDep,
) -> RequirementResponse:
    service = _service(session, context, correlation_id, extractor)
    requirement = await service.approve(requirement_id, note=payload.note)
    await session.commit()
    return RequirementResponse.model_validate(await service.get_requirement(requirement.id))


@item_router.post(
    "/{requirement_id}/reject",
    response_model=RequirementResponse,
    summary="Reject a requirement",
)
async def reject(
    requirement_id: uuid.UUID,
    payload: ReviewRequest,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    extractor: RequirementExtractorDep,
) -> RequirementResponse:
    service = _service(session, context, correlation_id, extractor)
    requirement = await service.reject(requirement_id, note=payload.note)
    await session.commit()
    return RequirementResponse.model_validate(await service.get_requirement(requirement.id))


@item_router.patch(
    "/{requirement_id}",
    response_model=RequirementResponse,
    summary="Edit a requirement",
)
async def edit(
    requirement_id: uuid.UUID,
    payload: EditRequest,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    extractor: RequirementExtractorDep,
) -> RequirementResponse:
    service = _service(session, context, correlation_id, extractor)
    requirement = await service.edit(
        requirement_id,
        statement=payload.statement,
        kind=payload.kind,
        priority=payload.priority,
        category=payload.category,
        acceptance_criteria=payload.acceptance_criteria,
    )
    await session.commit()
    return RequirementResponse.model_validate(await service.get_requirement(requirement.id))
