"""The analysis worker's authority, which is the one thing it could get badly wrong.

The same argument :mod:`tests.integration.test_requirement_worker` makes,
applied to the second background task. A task has no request and therefore
no token; the convenient move is to give it a role that can do anything,
and the cost is that a run becomes a way to do things the person who
started it could not.

One difference matters here. Analysis is gated on ``requirement:analyse``
rather than ``requirement:extract``, because it spends model calls on a
path that has no rule-based fallback. Worth stating plainly: **today every
role that grants extract also grants analyse**, so no test can show a role
holding one and not the other. The separation buys the ability to narrow
analysis later without re-plumbing it, and the worker re-checking the
specific permission is what will make that narrowing take effect. The
viewer tests below are what demonstrate the check runs at all.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select

from app.database.session import session_scope
from app.models.enums import AnalysisRunStatus, OrganizationRole, Permission
from app.models.finding import AnalysisRun, Finding
from app.models.identity import OrganizationMember, User
from app.workers.analysis_tasks import (
    AUTHORITY_WITHDRAWN,
    _context_for,
    analyse_requirements,
)
from tests.integration.analysis_helpers import StubAnalyst, start_analysis
from tests.integration.helpers import Account

pytestmark = pytest.mark.integration


async def run_row(run_id: str) -> AnalysisRun:
    async with session_scope() as session:
        run = await session.get(AnalysisRun, uuid.UUID(run_id))
        assert run is not None
        return run


async def execute(run_id: str, analyst: object | None = None) -> AnalysisRunStatus:
    async with session_scope() as session:
        return await analyse_requirements(
            session,
            run_id=uuid.UUID(run_id),
            analyst=analyst or StubAnalyst(),  # type: ignore[arg-type]
        )


async def queued(client: AsyncClient, account: Account, project_id: str) -> str:
    return str((await start_analysis(client, account, project_id))["id"])


class TestAuthorityIsRebuiltNotBorrowed:
    async def test_the_requesters_real_role_is_used(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = extracted_project
        run_id = await queued(document_client, account, project_id)

        async with session_scope() as session:
            stored = await session.get(AnalysisRun, uuid.UUID(run_id))
            assert stored is not None
            context = await _context_for(session, stored)

        assert context is not None
        assert context.user_id == uuid.UUID(account.user_id)
        assert context.organization_role is OrganizationRole.OWNER
        assert context.has(Permission.REQUIREMENT_ANALYSE)

    async def test_the_organisation_comes_from_the_run(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """Never from anything the task was handed."""
        account, project_id, _ = extracted_project
        run_id = await queued(document_client, account, project_id)

        async with session_scope() as session:
            stored = await session.get(AnalysisRun, uuid.UUID(run_id))
            assert stored is not None
            context = await _context_for(session, stored)

        assert context is not None
        assert str(context.organization_id) == account.organization_id


class TestWithdrawnAuthority:
    async def test_a_requester_removed_from_the_organisation_stops_the_run(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = extracted_project
        run_id = await queued(document_client, account, project_id)

        async with session_scope() as session:
            await session.execute(
                delete(OrganizationMember).where(
                    OrganizationMember.user_id == uuid.UUID(account.user_id)
                )
            )

        status = await execute(run_id)

        assert status is AnalysisRunStatus.FAILED
        assert (await run_row(run_id)).error_message == AUTHORITY_WITHDRAWN

    async def test_a_deactivated_requester_stops_the_run(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = extracted_project
        run_id = await queued(document_client, account, project_id)

        async with session_scope() as session:
            user = await session.get(User, uuid.UUID(account.user_id))
            assert user is not None
            user.is_active = False

        status = await execute(run_id)

        assert status is AnalysisRunStatus.FAILED

    async def test_a_narrowed_role_stops_the_run(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """A role can be narrowed between queueing and execution."""
        account, project_id, _ = extracted_project
        run_id = await queued(document_client, account, project_id)

        async with session_scope() as session:
            membership = (
                await session.execute(
                    select(OrganizationMember).where(
                        OrganizationMember.user_id == uuid.UUID(account.user_id)
                    )
                )
            ).scalar_one()
            membership.role = OrganizationRole.VIEWER.value

        status = await execute(run_id)

        assert status is AnalysisRunStatus.FAILED
        assert (await run_row(run_id)).error_message == AUTHORITY_WITHDRAWN

    async def test_a_stopped_run_writes_no_findings(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = extracted_project
        run_id = await queued(document_client, account, project_id)

        async with session_scope() as session:
            await session.execute(
                delete(OrganizationMember).where(
                    OrganizationMember.user_id == uuid.UUID(account.user_id)
                )
            )

        await execute(run_id)

        async with session_scope() as session:
            assert (await session.execute(select(Finding))).scalars().all() == []

    async def test_a_stopped_run_does_not_claim_to_be_running(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """A user watching a spinner forever is the worst outcome here."""
        account, project_id, _ = extracted_project
        run_id = await queued(document_client, account, project_id)

        async with session_scope() as session:
            await session.execute(
                delete(OrganizationMember).where(
                    OrganizationMember.user_id == uuid.UUID(account.user_id)
                )
            )

        await execute(run_id)

        stored = await run_row(run_id)
        assert stored.status == AnalysisRunStatus.FAILED.value
        assert stored.finished_at is not None


class TestMissingWork:
    async def test_an_unknown_run_id_is_not_an_exception(self) -> None:
        """The broker can hand over an id whose row has since gone."""
        status = await execute(str(uuid.uuid4()))

        assert status is AnalysisRunStatus.FAILED
