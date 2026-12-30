"""The worker's authority, which is the one thing it could get badly wrong.

A background task has no request and therefore no token. The convenient
move is to give it a role that can do anything; the cost is that a run then
becomes a way to do things the person who started it could not. So the
context is rebuilt from the organisation stored on the run and the
**current** membership of whoever asked, and these tests are what make that
claim checkable.

Each one removes some part of the requester's standing and asserts the run
stops with an explanation rather than proceeding on borrowed authority.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select

from app.database.session import session_scope
from app.models.enums import (
    OrganizationRole,
    Permission,
    RequirementRunStatus,
    RequirementSource,
)
from app.models.identity import OrganizationMember, User
from app.models.requirement import Requirement, RequirementRun
from app.schemas.extraction import RequirementCandidate
from app.workers.requirement_tasks import (
    AUTHORITY_WITHDRAWN,
    _context_for,
    extract_requirements,
)
from tests.integration.helpers import Account
from tests.integration.requirement_helpers import Stub, start

pytestmark = pytest.mark.integration


async def run_row(run_id: str) -> RequirementRun:
    async with session_scope() as session:
        run = await session.get(RequirementRun, uuid.UUID(run_id))
        assert run is not None
        return run


async def execute(run_id: str, extractor: object | None = None) -> RequirementRunStatus:
    async with session_scope() as session:
        return await extract_requirements(
            session,
            run_id=uuid.UUID(run_id),
            extractor=extractor or Stub(),  # type: ignore[arg-type]
        )


#: A proposal quoting the fixture verbatim, so it grounds and is written.
#: An extractor that produces nothing cannot show a double write.
GROUNDED = RequirementCandidate(
    statement="The refund window shall be thirty calendar days from the date of delivery.",
    quote="REQ-010 The refund window shall be thirty calendar days from the date of",
    source=RequirementSource.MODEL,
    external_ref="REQ-010",
)


class TestAuthorityIsRebuiltNotBorrowed:
    async def test_the_requesters_real_role_is_used(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        async with session_scope() as session:
            stored = await session.get(RequirementRun, uuid.UUID(run["id"]))
            assert stored is not None
            context = await _context_for(session, stored)

        assert context is not None
        assert context.user_id == uuid.UUID(account.user_id)
        assert context.organization_role is OrganizationRole.OWNER
        assert context.has(Permission.REQUIREMENT_EXTRACT)

    async def test_the_organisation_comes_from_the_run(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """Never from anything the task was handed."""
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        async with session_scope() as session:
            stored = await session.get(RequirementRun, uuid.UUID(run["id"]))
            assert stored is not None
            context = await _context_for(session, stored)

        assert context is not None
        assert str(context.organization_id) == account.organization_id


class TestWithdrawnAuthority:
    async def test_a_requester_removed_from_the_organisation_stops_the_run(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        async with session_scope() as session:
            await session.execute(
                delete(OrganizationMember).where(
                    OrganizationMember.user_id == uuid.UUID(account.user_id)
                )
            )

        status = await execute(run["id"])

        assert status is RequirementRunStatus.FAILED
        assert (await run_row(run["id"])).error_message == AUTHORITY_WITHDRAWN

    async def test_a_deactivated_requester_stops_the_run(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        async with session_scope() as session:
            user = await session.get(User, uuid.UUID(account.user_id))
            assert user is not None
            user.is_active = False

        status = await execute(run["id"])

        assert status is RequirementRunStatus.FAILED

    async def test_a_narrowed_role_stops_the_run(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """A role can be narrowed between queueing and execution.

        The result of this run is what later phases build code from, so the
        permission is re-checked rather than taken from when it was queued.
        """
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        async with session_scope() as session:
            membership = (
                await session.execute(
                    select(OrganizationMember).where(
                        OrganizationMember.user_id == uuid.UUID(account.user_id)
                    )
                )
            ).scalar_one()
            membership.role = OrganizationRole.VIEWER.value

        status = await execute(run["id"])

        assert status is RequirementRunStatus.FAILED
        assert (await run_row(run["id"])).error_message == AUTHORITY_WITHDRAWN

    async def test_a_stopped_run_writes_nothing(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        async with session_scope() as session:
            await session.execute(
                delete(OrganizationMember).where(
                    OrganizationMember.user_id == uuid.UUID(account.user_id)
                )
            )

        await execute(run["id"])

        async with session_scope() as session:
            rows = (await session.execute(select(Requirement))).scalars().all()
            assert rows == []

    async def test_a_stopped_run_does_not_claim_to_be_running(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """A user watching a spinner forever is the worst outcome here."""
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        async with session_scope() as session:
            await session.execute(
                delete(OrganizationMember).where(
                    OrganizationMember.user_id == uuid.UUID(account.user_id)
                )
            )

        await execute(run["id"])

        stored = await run_row(run["id"])
        assert stored.status == RequirementRunStatus.FAILED.value
        assert stored.finished_at is not None


class TestMissingWork:
    async def test_an_unknown_run_id_is_not_an_exception(self) -> None:
        """The broker can hand over an id whose row has since gone."""
        status = await execute(str(uuid.uuid4()))

        assert status is RequirementRunStatus.FAILED


class TestADeliveredTwiceRun:
    """The same run handed over twice must not be extracted twice.

    ``ListQueueBroker`` does not acknowledge, so a worker restart re-reads
    what is still on the queue. The second delivery used to re-extract the
    whole project and die partway through on
    ``uq_requirement_run_ordinal``, leaving a run stuck at "running" beside
    a half-written requirement set. Seen in a real worker log, not imagined.
    """

    async def test_the_second_delivery_is_a_no_op(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        first = await execute(run["id"], Stub(candidates=[GROUNDED]))
        second = await execute(run["id"], Stub(candidates=[GROUNDED]))

        assert second is first, "a redelivery must report what already happened"

    async def test_the_requirements_are_not_written_twice(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        await execute(run["id"], Stub(candidates=[GROUNDED]))
        async with session_scope() as session:
            before = len((await session.execute(select(Requirement))).scalars().all())
        assert before == 1, "the fixture must write something for this to mean anything"

        await execute(run["id"], Stub(candidates=[GROUNDED]))

        async with session_scope() as session:
            after = len((await session.execute(select(Requirement))).scalars().all())
        assert after == before

    async def test_a_finished_run_keeps_its_result(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """The redelivery must not reset the run it finds already done."""
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)
        await execute(run["id"], Stub(candidates=[GROUNDED]))
        finished = await run_row(run["id"])
        settled_at, status = finished.finished_at, finished.status

        await execute(run["id"], Stub(candidates=[GROUNDED]))

        again = await run_row(run["id"])
        assert again.status == status
        assert again.finished_at == settled_at
