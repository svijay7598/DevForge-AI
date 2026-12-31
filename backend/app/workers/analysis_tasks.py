"""Background requirement analysis.

Shaped exactly like :mod:`app.workers.requirement_tasks`, including the two
properties that phase had to learn by watching it fail: the requester's
authority is **rebuilt** rather than borrowed, and a run that is not
``QUEUED`` is refused so a redelivery is a no-op.

Neither is theoretical. The broker has no acknowledgement, so a worker
restart re-reads what is still on the queue; without the status guard the
second delivery re-analyses everything and dies on
``uq_finding_run_ordinal`` part-way through, leaving a run that says
"running" for ever and half a finding list.

The run row is the record of what happened. A failure here still writes a
status and a message to it, because a run that vanishes leaves a user
watching a spinner with no way to find out why.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.requirements.analyst import AgentRequirementAnalyst
from app.core.logging import get_logger
from app.database.session import session_scope
from app.models.enums import AnalysisRunStatus, OrganizationRole, Permission
from app.models.finding import AnalysisRun
from app.repositories.identity_repository import (
    OrganizationMemberRepository,
    UserRepository,
)
from app.schemas.analysis import RequirementAnalyst
from app.services.analysis_service import AnalysisService
from app.services.authorization import AuthContext
from app.workers.broker import broker

logger = get_logger(__name__)

#: What the run records when the task itself failed. Deliberately free of
#: detail: an analysis traceback can quote requirement text, and requirement
#: text came out of a confidential document.
GENERIC_FAILURE = (
    "The analysis run did not complete. Nothing was lost — the requirements are "
    "unchanged and the run can be started again."
)

#: What the run records when the person who asked for it no longer may.
AUTHORITY_WITHDRAWN = (
    "The run was not completed because the person who requested it no longer has "
    "permission to analyse requirements in this organisation."
)


@broker.task(task_name="requirements.analyse")
async def analyse_requirements_task(run_id: str) -> str:
    """Broker entry point. Owns its own session; the request's is long gone."""
    async with session_scope() as session:
        status = await analyse_requirements(
            session,
            run_id=uuid.UUID(run_id),
            analyst=AgentRequirementAnalyst(),
        )
    return status.value


async def analyse_requirements(
    session: AsyncSession,
    *,
    run_id: uuid.UUID,
    analyst: RequirementAnalyst,
) -> AnalysisRunStatus:
    """Run one analysis to completion and return how it ended."""
    run = await session.get(AnalysisRun, run_id)
    if run is None:
        logger.warning("analysis.run_missing", run_id=str(run_id))
        return AnalysisRunStatus.FAILED

    if run.status != AnalysisRunStatus.QUEUED.value:
        # Already taken. See the module docstring; this is the same guard
        # extraction needed, for the same unacknowledged broker.
        #
        # A status check is not a lock: two workers could both read QUEUED.
        # The unique constraint is what makes that safe rather than silently
        # doubled, and the single-worker deployment is what makes it rare.
        logger.info("analysis.run_already_taken", run_id=str(run_id), status=run.status)
        return AnalysisRunStatus(run.status)

    context = await _context_for(session, run)
    if context is None:
        await _mark_failed(session, run_id, AUTHORITY_WITHDRAWN)
        return AnalysisRunStatus.FAILED

    service = AnalysisService(session, context, analyst=analyst)

    try:
        summary = await service.execute_run(run_id)
    except Exception:
        # Logged with the run id and no payload. Whatever the failure was,
        # the user needs the run to stop claiming it is running.
        logger.exception("analysis.run_failed", run_id=str(run_id))
        await session.rollback()
        await _mark_failed(session, run_id, GENERIC_FAILURE)
        return AnalysisRunStatus.FAILED

    logger.info(
        "analysis.run_complete",
        run_id=str(run_id),
        status=summary.run.status,
        findings=len(summary.findings),
        unanchored=len(summary.refused),
    )
    return AnalysisRunStatus(summary.run.status)


async def _context_for(session: AsyncSession, run: AnalysisRun) -> AuthContext | None:
    """Rebuild the requester's authority — their real role, not a borrowed one.

    The worker has no request and therefore no token, and it must not become
    the way round authorisation. So the context is reconstructed from the
    organisation stored on the run and the **current** membership of the
    person who asked, and the service then performs its usual checks against
    it. Giving the worker an owner role instead would be convenient and
    would mean a run could do things the person who started it could not.

    Returns ``None`` when the requester is gone or no longer permitted,
    which the caller turns into a failed run with a plain explanation.
    """
    if run.requested_by_id is None:
        logger.warning("analysis.run_unattributed", run_id=str(run.id))
        return None

    user = await UserRepository(session).get(run.requested_by_id)
    if user is None or not user.is_active:
        return None

    membership = await OrganizationMemberRepository(session).get_membership(
        user_id=user.id, organization_id=run.organization_id
    )
    if membership is None:
        return None

    context = AuthContext.build(
        user=user,
        organization_id=run.organization_id,
        organization_role=OrganizationRole(membership.role),
    )
    # Re-checked here rather than relied upon from when the run was queued:
    # a role can be narrowed between queueing and execution, and analysis
    # spends model calls.
    if not context.has(Permission.REQUIREMENT_ANALYSE):
        return None
    return context


async def _mark_failed(session: AsyncSession, run_id: uuid.UUID, message: str) -> None:
    run = await session.get(AnalysisRun, run_id)
    if run is None:
        return
    run.status = AnalysisRunStatus.FAILED.value
    run.finished_at = datetime.now(UTC)
    run.error_message = message
    await session.flush()
