"""Background requirement extraction.

Shaped exactly like :mod:`app.workers.document_tasks`, for the same two
reasons. A run reads every page of every processed document in a project and
makes several model calls, which is not a thing to hold an HTTP connection
open for. And the task itself is deliberately thin — :func:`extract_requirements`
does the work and takes a session — so the whole path is testable with no
broker, no Redis and no credentials.

The run row is the record of what happened. A failure here still writes a
status and a message to it, because a run that vanishes leaves a user
watching a spinner with no way to find out why.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.requirements.extractor import AgentRequirementExtractor
from app.core.logging import get_logger
from app.database.session import session_scope
from app.models.enums import OrganizationRole, Permission, RequirementRunStatus
from app.models.requirement import RequirementRun
from app.repositories.identity_repository import (
    OrganizationMemberRepository,
    UserRepository,
)
from app.schemas.extraction import RequirementExtractor
from app.services.authorization import AuthContext
from app.services.requirements_service import RequirementsService
from app.workers.broker import broker

logger = get_logger(__name__)

#: What the run records when the task itself failed. Deliberately free of
#: detail: an extraction traceback can quote document text, and document
#: text is confidential.
GENERIC_FAILURE = (
    "The extraction run did not complete. Nothing was lost — the documents are "
    "unchanged and the run can be started again."
)

#: What the run records when the person who asked for it no longer may.
AUTHORITY_WITHDRAWN = (
    "The run was not completed because the person who requested it no longer has "
    "permission to extract requirements in this organisation."
)


@broker.task(task_name="requirements.extract")
async def extract_requirements_task(run_id: str) -> str:
    """Broker entry point. Owns its own session; the request's is long gone."""
    async with session_scope() as session:
        status = await extract_requirements(
            session,
            run_id=uuid.UUID(run_id),
            extractor=AgentRequirementExtractor(),
        )
    return status.value


async def extract_requirements(
    session: AsyncSession,
    *,
    run_id: uuid.UUID,
    extractor: RequirementExtractor,
) -> RequirementRunStatus:
    """Run one extraction to completion and return how it ended."""
    run = await session.get(RequirementRun, run_id)
    if run is None:
        logger.warning("requirements.run_missing", run_id=str(run_id))
        return RequirementRunStatus.FAILED

    if run.status != RequirementRunStatus.QUEUED.value:
        # Already taken. The broker has no acknowledgement, so a task can be
        # delivered twice -- a worker restart re-reads what is still on the
        # queue. Without this the second delivery re-extracts everything and
        # dies on ``uq_requirement_run_ordinal`` halfway through, leaving a
        # run that says "running" for ever and a half-written requirement
        # set. Observed, not theorised.
        #
        # A status check is not a lock: two workers could both read QUEUED.
        # The unique constraint is what makes that safe rather than silently
        # doubled, and the single-worker deployment is what makes it rare.
        # A proper claim -- ``UPDATE ... WHERE status = 'queued' RETURNING``
        # -- belongs with the acknowledged broker in a later phase.
        logger.info("requirements.run_already_taken", run_id=str(run_id), status=run.status)
        return RequirementRunStatus(run.status)

    context = await _context_for(session, run)
    if context is None:
        await _mark_failed(session, run_id, AUTHORITY_WITHDRAWN)
        return RequirementRunStatus.FAILED

    service = RequirementsService(session, context, extractor=extractor)

    try:
        summary = await service.execute_run(run_id)
    except Exception:
        # Logged with the run id and no payload. Whatever the failure was,
        # the user needs the run to stop claiming it is running.
        logger.exception("requirements.run_failed", run_id=str(run_id))
        await session.rollback()
        await _mark_failed(session, run_id, GENERIC_FAILURE)
        return RequirementRunStatus.FAILED

    logger.info(
        "requirements.run_complete",
        run_id=str(run_id),
        status=summary.run.status,
        grounded=summary.grounded,
    )
    return RequirementRunStatus(summary.run.status)


async def _context_for(session: AsyncSession, run: RequirementRun) -> AuthContext | None:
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
        logger.warning("requirements.run_unattributed", run_id=str(run.id))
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
    # a role can be narrowed between queueing and execution, and the result
    # of this run is what later phases build code from.
    if not context.has(Permission.REQUIREMENT_EXTRACT):
        return None
    return context


async def _mark_failed(session: AsyncSession, run_id: uuid.UUID, message: str) -> None:
    run = await session.get(RequirementRun, run_id)
    if run is None:
        return
    run.status = RequirementRunStatus.FAILED.value
    run.finished_at = datetime.now(UTC)
    run.error_message = message
    await session.flush()
