"""Requirement analysis endpoints.

Thin, like the rest of the API layer: validate, delegate, serialise. The one
thing decided here is *which analyst the service gets* — the service cannot
import the agent layer (import contract C3), so the wiring happens at this
edge.

Starting a run returns immediately with the run row. The work happens in a
worker and the client polls. A failure to reach the broker is reported as
``queued: false`` rather than as an error, because the run was genuinely
recorded and a user watching a spinner forever is worse than one told
plainly that the job did not get picked up.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import (
    AuthContextDep,
    CorrelationIdDep,
    RequirementAnalystDep,
    SessionDep,
)
from app.core.logging import get_logger
from app.models.enums import FindingKind, FindingStatus, QuestionStatus
from app.schemas.findings import (
    AnalysisRunListResponse,
    AnalysisRunResponse,
    AnswerRequest,
    FindingListResponse,
    FindingResponse,
    FindingReviewRequest,
    PromoteRequest,
    QuestionListResponse,
    QuestionResponse,
    StartAnalysisResponse,
)
from app.schemas.requirements import RequirementResponse
from app.services.analysis_service import AnalysisService
from app.workers.analysis_tasks import analyse_requirements_task

logger = get_logger(__name__)

router = APIRouter(prefix="/projects/{project_id}/analysis", tags=["analysis"])
#: Runs, findings and questions addressed by their own id, so a client
#: holding one does not have to remember which project it belongs to.
item_router = APIRouter(prefix="/analysis", tags=["analysis"])


def _service(
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    analyst: RequirementAnalystDep,
) -> AnalysisService:
    return AnalysisService(
        session,
        context,
        analyst=analyst,
        correlation_id=correlation_id,
    )


@router.post(
    "/runs",
    response_model=StartAnalysisResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start an analysis run",
)
async def start_run(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    analyst: RequirementAnalystDep,
) -> StartAnalysisResponse:
    service = _service(session, context, correlation_id, analyst)
    run = await service.start_run(project_id)
    await session.commit()
    await session.refresh(run)

    queued = True
    try:
        await analyse_requirements_task.kiq(str(run.id))
    except Exception:  # noqa: BLE001 - a broker outage must not lose the run
        # The run row is already committed, so it is recoverable: an
        # operator can requeue it. Failing the request here would hide a
        # record that exists.
        logger.exception("analysis.enqueue_failed", run_id=str(run.id))
        queued = False

    return StartAnalysisResponse(run=AnalysisRunResponse.model_validate(run), queued=queued)


@router.get("/runs", response_model=AnalysisRunListResponse, summary="List analysis runs")
async def list_runs(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    analyst: RequirementAnalystDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> AnalysisRunListResponse:
    service = _service(session, context, correlation_id, analyst)
    runs = await service.list_runs(project_id, limit=limit)
    return AnalysisRunListResponse(items=[AnalysisRunResponse.model_validate(run) for run in runs])


@item_router.get(
    "/runs/{run_id}",
    response_model=AnalysisRunResponse,
    summary="Read one analysis run",
)
async def get_run(
    run_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    analyst: RequirementAnalystDep,
) -> AnalysisRunResponse:
    service = _service(session, context, correlation_id, analyst)
    return AnalysisRunResponse.model_validate(await service.get_run(run_id))


@item_router.get(
    "/runs/{run_id}/findings",
    response_model=FindingListResponse,
    summary="List a run's findings",
)
async def list_findings(
    run_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    analyst: RequirementAnalystDep,
    kind: FindingKind | None = None,
    finding_status: Annotated[FindingStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FindingListResponse:
    service = _service(session, context, correlation_id, analyst)
    items, total, by_kind, by_status = await service.list_findings(
        run_id, kind=kind, status=finding_status, limit=limit, offset=offset
    )
    return FindingListResponse(
        items=[FindingResponse.model_validate(item) for item in items],
        total=total,
        counts_by_kind=by_kind,
        counts_by_status=by_status,
    )


@item_router.get(
    "/runs/{run_id}/questions",
    response_model=QuestionListResponse,
    summary="List a run's clarification questions",
)
async def list_questions(
    run_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    analyst: RequirementAnalystDep,
    question_status: Annotated[QuestionStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> QuestionListResponse:
    service = _service(session, context, correlation_id, analyst)
    items, counts = await service.list_questions(
        run_id, status=question_status, limit=limit, offset=offset
    )
    # Derived from the run's own totals rather than from the page. They
    # agree today because a run writes at most as many questions as a page
    # holds; a `total` that is really a page length is a number that stops
    # being true the moment that stops being so.
    total = (
        counts.get(question_status.value, 0)
        if question_status is not None
        else sum(counts.values())
    )
    return QuestionListResponse(
        items=[QuestionResponse.model_validate(item) for item in items],
        total=total,
        counts=counts,
    )


@item_router.post(
    "/findings/{finding_id}/accept",
    response_model=FindingResponse,
    summary="Accept a finding",
)
async def accept(
    finding_id: uuid.UUID,
    payload: FindingReviewRequest,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    analyst: RequirementAnalystDep,
) -> FindingResponse:
    service = _service(session, context, correlation_id, analyst)
    finding = await service.accept(finding_id, note=payload.note)
    await session.commit()
    return FindingResponse.model_validate(await service.get_finding(finding.id))


@item_router.post(
    "/findings/{finding_id}/dismiss",
    response_model=FindingResponse,
    summary="Dismiss a finding",
)
async def dismiss(
    finding_id: uuid.UUID,
    payload: FindingReviewRequest,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    analyst: RequirementAnalystDep,
) -> FindingResponse:
    service = _service(session, context, correlation_id, analyst)
    finding = await service.dismiss(finding_id, note=payload.note)
    await session.commit()
    return FindingResponse.model_validate(await service.get_finding(finding.id))


@item_router.post(
    "/questions/{question_id}/answer",
    response_model=QuestionResponse,
    summary="Answer a clarification question",
)
async def answer(
    question_id: uuid.UUID,
    payload: AnswerRequest,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    analyst: RequirementAnalystDep,
) -> QuestionResponse:
    service = _service(session, context, correlation_id, analyst)
    question = await service.answer(question_id, answer=payload.answer)
    await session.commit()
    return QuestionResponse.model_validate(await service.get_question(question.id))


@item_router.post(
    "/questions/{question_id}/dismiss",
    response_model=QuestionResponse,
    summary="Dismiss a clarification question",
)
async def dismiss_question(
    question_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    analyst: RequirementAnalystDep,
) -> QuestionResponse:
    service = _service(session, context, correlation_id, analyst)
    question = await service.dismiss_question(question_id)
    await session.commit()
    return QuestionResponse.model_validate(await service.get_question(question.id))


@item_router.post(
    "/questions/{question_id}/promote",
    response_model=RequirementResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Promote an answered question to a requirement",
)
async def promote(
    question_id: uuid.UUID,
    payload: PromoteRequest,
    session: SessionDep,
    context: AuthContextDep,
    correlation_id: CorrelationIdDep,
    analyst: RequirementAnalystDep,
) -> RequirementResponse:
    """Creates a requirement marked ``human``, status ``proposed``.

    Separate from answering on purpose, and still subject to approval. See
    :class:`~app.schemas.findings.PromoteRequest`.
    """
    service = _service(session, context, correlation_id, analyst)
    requirement = await service.promote(question_id, statement=payload.statement)
    await session.commit()
    return RequirementResponse.model_validate(await service.get_requirement(requirement.id))
