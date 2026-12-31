"""Requirement intelligence, end to end against a real Postgres.

Four claims only a live stack can settle.

**Grounded or unresolved.** A proposal whose quote is not in any page does
not become a requirement. It is recorded as unresolved, with the reason, and
counted — so the guard is visible rather than merely asserted in a unit
test. This is the claim the whole phase rests on and it gets the most
coverage here.

**It works with no credentials.** Every test in this file runs against the
mock provider. The rule engine extracts, the grounding check verifies, and
the review workflow operates with no network at all.

**It is tenant-isolated.** Three new tables and a new SQL path, so they get
the treatment ADR-0008 requires of every other one: a second organisation
retrieves nothing, including for ids it somehow already knows.

**Approval means something.** An unresolved entry cannot be approved, an
edit never destroys what the document said, and an edit to an approved
requirement withdraws the approval.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.database.session import session_scope
from app.models.enums import RequirementSource, RequirementStatus
from app.models.requirement import Requirement, RequirementEvidence, RequirementRun
from app.schemas.extraction import RequirementCandidate, UnresolvedItem
from app.utils.text import normalise_for_match
from tests.integration.helpers import (
    Account,
    create_project,
    headers_for,
    join_organization,
    register,
)
from tests.integration.requirement_helpers import (
    SRS,
    Stub,
    a_page,
    real_extractor,
    requirements_of,
    run_with,
    start,
)

pytestmark = pytest.mark.integration


# -------------------------------------------------------------------- tests


class TestStartingARun:
    async def test_a_run_is_accepted_and_recorded(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project

        run = await start(document_client, account, project_id)

        assert run["status"] == "queued"
        assert run["document_count"] >= 1

    async def test_a_project_with_no_documents_is_refused(
        self, document_client: AsyncClient
    ) -> None:
        """ "No documents" and "documents that failed" need different actions."""
        account = await register(
            document_client, email="empty@harrier.example.com", organization_name="Empty"
        )
        created = await create_project(document_client, account, "Nothing Here")

        response = await document_client.post(
            f"/api/v1/projects/{created['id']}/requirements/runs", headers=account.auth
        )

        assert response.status_code == 422
        assert "no processed documents" in response.json()["detail"]

    async def test_a_second_concurrent_run_is_refused(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """Two runs would each read every page to produce a duplicate list."""
        account, project_id = requirements_project
        await start(document_client, account, project_id)

        response = await document_client.post(
            f"/api/v1/projects/{project_id}/requirements/runs", headers=account.auth
        )

        assert response.status_code == 409

    async def test_the_extractor_is_given_the_documents_pages(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)
        stub = Stub()

        await run_with(stub, run["id"])

        assert stub.pages
        assert all(page.text for page in stub.pages)
        assert a_page(stub.pages).document_filename == SRS


class TestTheGroundingGuard:
    """The rule the phase turns on."""

    async def test_an_ungrounded_proposal_never_becomes_a_requirement(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)
        invention = RequirementCandidate(
            statement="The platform shall waive all fees for premium merchants.",
            quote="The platform shall waive all fees for premium merchants.",
            source=RequirementSource.MODEL,
            external_ref="REQ-900",
        )

        await run_with(Stub(candidates=[invention]), run["id"])

        body = await requirements_of(document_client, account, project_id)
        assert body["total"] == 1
        stored = body["items"][0]
        assert stored["status"] == RequirementStatus.UNRESOLVED.value
        assert stored["evidence"] == []
        assert "does not appear" in stored["unresolved_reason"]

    async def test_the_run_counts_what_it_refused(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """The number that says whether the guard is doing anything."""
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)
        invention = RequirementCandidate(
            statement="The platform shall waive all fees for premium merchants.",
            quote="The platform shall waive all fees for premium merchants.",
            source=RequirementSource.MODEL,
        )

        await run_with(Stub(candidates=[invention]), run["id"])

        detail = await document_client.get(
            f"/api/v1/requirements/runs/{run['id']}", headers=account.auth
        )
        body = detail.json()
        assert body["ungrounded_count"] == 1
        assert body["requirement_count"] == 0

    async def test_a_grounded_proposal_keeps_its_page_and_quote(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        probe = Stub()
        await run_with(probe, run["id"])
        source = a_page(probe.pages)
        sentence = source.text.strip().splitlines()[0][:80].strip()

        second = await start(document_client, account, project_id)
        await run_with(
            Stub(
                candidates=[
                    RequirementCandidate(
                        statement="Taken verbatim from the document.",
                        quote=sentence,
                        source=RequirementSource.MODEL,
                    )
                ]
            ),
            second["id"],
        )

        body = await requirements_of(document_client, account, project_id, run_id=second["id"])
        stored = body["items"][0]
        assert stored["status"] == RequirementStatus.PROPOSED.value
        assert stored["evidence"]
        evidence = stored["evidence"][0]
        assert evidence["document_id"]
        assert evidence["page_start"] >= 1
        assert evidence["quote"] in source.text

    async def test_a_document_with_no_requirements_yields_none(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """The empty answer. An extractor that finds nothing must store nothing."""
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        await run_with(Stub(), run["id"])

        body = await requirements_of(document_client, account, project_id)
        assert body["total"] == 0

    async def test_every_stored_requirement_has_evidence(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """The invariant, checked against the database rather than the API.

        Every requirement whose status is not ``unresolved`` must carry at
        least one evidence row. Nothing else in the system enforces this.
        """
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        await run_with(real_extractor(), run["id"])

        async with session_scope() as session:
            rows = (
                (
                    await session.execute(
                        select(Requirement).where(
                            Requirement.status != RequirementStatus.UNRESOLVED.value
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert rows, "the run produced no requirements to check"
            for requirement in rows:
                count = await session.scalar(
                    select(func.count())
                    .select_from(RequirementEvidence)
                    .where(RequirementEvidence.requirement_id == requirement.id)
                )
                assert count and count >= 1, f"{requirement.id} has no evidence"


class TestUnresolvedItems:
    async def test_an_unresolved_item_states_why(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)
        noticed = UnresolvedItem(
            note="The settlement fee is left undecided.",
            reason="The source marks it TBD, so there is no requirement to state yet.",
        )

        await run_with(Stub(unresolved=[noticed]), run["id"])

        body = await requirements_of(document_client, account, project_id)
        stored = body["items"][0]
        assert stored["status"] == RequirementStatus.UNRESOLVED.value
        assert "TBD" in stored["unresolved_reason"]

    async def test_an_unresolved_item_cannot_be_approved(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """The path by which an open question becomes an authorised feature."""
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)
        await run_with(
            Stub(unresolved=[UnresolvedItem(note="Undecided.", reason="Marked TBD.")]),
            run["id"],
        )
        body = await requirements_of(document_client, account, project_id)
        requirement_id = body["items"][0]["id"]

        response = await document_client.post(
            f"/api/v1/requirements/{requirement_id}/approve",
            json={},
            headers=account.auth,
        )

        assert response.status_code == 422
        assert "unresolved" in response.json()["detail"].lower()

    async def test_an_unresolved_item_may_be_rejected(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)
        await run_with(
            Stub(unresolved=[UnresolvedItem(note="Undecided.", reason="Marked TBD.")]),
            run["id"],
        )
        body = await requirements_of(document_client, account, project_id)

        response = await document_client.post(
            f"/api/v1/requirements/{body['items'][0]['id']}/reject",
            json={"note": "Chased with the commercial team."},
            headers=account.auth,
        )

        assert response.status_code == 200
        assert response.json()["status"] == RequirementStatus.REJECTED.value


class TestReview:
    @pytest.fixture
    async def reviewed(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> tuple[Account, str, str]:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)
        await run_with(real_extractor(), run["id"])
        body = await requirements_of(
            document_client, account, project_id, status=RequirementStatus.PROPOSED.value
        )
        assert body["items"], "the real extractor found nothing to review"
        return account, project_id, body["items"][0]["id"]

    async def test_a_requirement_can_be_approved(
        self, document_client: AsyncClient, reviewed: tuple[Account, str, str]
    ) -> None:
        account, _, requirement_id = reviewed

        response = await document_client.post(
            f"/api/v1/requirements/{requirement_id}/approve",
            json={"note": "Confirmed with the product owner."},
            headers=account.auth,
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == RequirementStatus.APPROVED.value
        assert body["reviewed_at"] is not None
        assert body["review_note"] == "Confirmed with the product owner."

    async def test_an_edit_keeps_what_the_document_said(
        self, document_client: AsyncClient, reviewed: tuple[Account, str, str]
    ) -> None:
        """The evidence span was verified against the original text.

        If an edit could replace it, the grounding guarantee would expire
        the first time somebody fixed a typo.
        """
        account, _, requirement_id = reviewed
        before = await document_client.get(
            f"/api/v1/requirements/{requirement_id}", headers=account.auth
        )
        original = before.json()["original_statement"]

        response = await document_client.patch(
            f"/api/v1/requirements/{requirement_id}",
            json={"statement": "A reviewer's clearer wording."},
            headers=account.auth,
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["statement"] == "A reviewer's clearer wording."
        assert body["original_statement"] == original
        # The evidence quote is the document's words verbatim -- line breaks
        # included -- while the statement is the tidied form, so they are
        # compared with whitespace collapsed rather than literally.
        assert normalise_for_match(body["evidence"][0]["quote"]) in normalise_for_match(original)

    async def test_editing_an_approved_requirement_withdraws_the_approval(
        self, document_client: AsyncClient, reviewed: tuple[Account, str, str]
    ) -> None:
        """The approval was for different words."""
        account, _, requirement_id = reviewed
        await document_client.post(
            f"/api/v1/requirements/{requirement_id}/approve", json={}, headers=account.auth
        )

        response = await document_client.patch(
            f"/api/v1/requirements/{requirement_id}",
            json={"statement": "Reworded after approval."},
            headers=account.auth,
        )

        body = response.json()
        assert body["status"] == RequirementStatus.PROPOSED.value
        assert body["reviewed_at"] is None

    async def test_an_edit_cannot_change_the_evidence(
        self, document_client: AsyncClient, reviewed: tuple[Account, str, str]
    ) -> None:
        account, _, requirement_id = reviewed
        before = await document_client.get(
            f"/api/v1/requirements/{requirement_id}", headers=account.auth
        )

        await document_client.patch(
            f"/api/v1/requirements/{requirement_id}",
            json={"statement": "Reworded.", "external_ref": "REQ-999", "evidence": []},
            headers=account.auth,
        )

        after = await document_client.get(
            f"/api/v1/requirements/{requirement_id}", headers=account.auth
        )
        assert after.json()["evidence"] == before.json()["evidence"]
        assert after.json()["external_ref"] == before.json()["external_ref"]

    async def test_the_counts_follow_the_decisions(
        self, document_client: AsyncClient, reviewed: tuple[Account, str, str]
    ) -> None:
        account, project_id, requirement_id = reviewed
        await document_client.post(
            f"/api/v1/requirements/{requirement_id}/approve", json={}, headers=account.auth
        )

        body = await requirements_of(document_client, account, project_id)

        assert body["counts"].get(RequirementStatus.APPROVED.value) == 1


class TestAccess:
    @pytest.fixture
    async def with_viewer(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> tuple[Account, Account, str]:
        owner, project_id = requirements_project
        viewer = await register(
            document_client, email="viewer@harrier.example.com", organization_name="Side"
        )
        await join_organization(
            user_id=viewer.user_id, organization_id=owner.organization_id, role="viewer"
        )
        # An organisation viewer who is not a project member reaches no
        # project at all -- ``effective_project_permissions`` returns an
        # empty set. Membership is what gives them anything to be refused
        # *from*, which is what these tests are about.
        added = await document_client.post(
            f"/api/v1/projects/{project_id}/members",
            json={"user_id": viewer.user_id, "role": "viewer"},
            headers=owner.auth,
        )
        assert added.status_code == 201, added.text
        return owner, viewer, project_id

    async def test_a_viewer_may_read_requirements(
        self, document_client: AsyncClient, with_viewer: tuple[Account, Account, str]
    ) -> None:
        owner, viewer, project_id = with_viewer

        response = await document_client.get(
            f"/api/v1/projects/{project_id}/requirements",
            headers=headers_for(viewer, owner.organization_id),
        )

        assert response.status_code == 200, response.text

    async def test_a_viewer_may_not_start_a_run(
        self, document_client: AsyncClient, with_viewer: tuple[Account, Account, str]
    ) -> None:
        owner, viewer, project_id = with_viewer

        response = await document_client.post(
            f"/api/v1/projects/{project_id}/requirements/runs",
            headers=headers_for(viewer, owner.organization_id),
        )

        assert response.status_code == 403, response.text

    async def test_a_viewer_may_not_approve(
        self, document_client: AsyncClient, with_viewer: tuple[Account, Account, str]
    ) -> None:
        owner, viewer, project_id = with_viewer
        run = await start(document_client, owner, project_id)
        await run_with(real_extractor(), run["id"])
        body = await requirements_of(document_client, owner, project_id)
        requirement_id = body["items"][0]["id"]

        response = await document_client.post(
            f"/api/v1/requirements/{requirement_id}/approve",
            json={},
            headers=headers_for(viewer, owner.organization_id),
        )

        assert response.status_code == 403, response.text


class TestTenantIsolation:
    async def test_another_organisation_sees_no_requirements(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        owner, project_id = requirements_project
        run = await start(document_client, owner, project_id)
        await run_with(real_extractor(), run["id"])
        stranger = await register(
            document_client, email="stranger@kite.example.com", organization_name="Kite"
        )

        response = await document_client.get(
            f"/api/v1/projects/{project_id}/requirements", headers=stranger.auth
        )

        # The project is not theirs, so it does not exist as far as they know.
        assert response.status_code in (403, 404), response.text

    async def test_a_known_requirement_id_is_not_reachable(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """A leaked id must not resolve across the tenant boundary."""
        owner, project_id = requirements_project
        run = await start(document_client, owner, project_id)
        await run_with(real_extractor(), run["id"])
        body = await requirements_of(document_client, owner, project_id)
        requirement_id = body["items"][0]["id"]

        stranger = await register(
            document_client, email="stranger2@kite.example.com", organization_name="Kite Two"
        )
        response = await document_client.get(
            f"/api/v1/requirements/{requirement_id}", headers=stranger.auth
        )

        assert response.status_code == 404, response.text

    async def test_a_known_run_id_is_not_reachable(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        owner, project_id = requirements_project
        run = await start(document_client, owner, project_id)
        stranger = await register(
            document_client, email="stranger3@kite.example.com", organization_name="Kite Three"
        )

        response = await document_client.get(
            f"/api/v1/requirements/runs/{run['id']}", headers=stranger.auth
        )

        assert response.status_code == 404, response.text


class TestPartialRuns:
    async def test_an_agent_failure_keeps_what_the_rules_found(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """A provider timeout must not discard an hour of document reading."""
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        probe = Stub()
        await run_with(probe, run["id"])
        sentence = a_page(probe.pages).text.strip().splitlines()[0][:80].strip()

        second = await start(document_client, account, project_id)
        await run_with(
            Stub(
                candidates=[
                    RequirementCandidate(
                        statement=sentence, quote=sentence, source=RequirementSource.RULE
                    )
                ],
                error="The classification agent did not complete.",
                used_model=True,
            ),
            second["id"],
        )

        detail = await document_client.get(
            f"/api/v1/requirements/runs/{second['id']}", headers=account.auth
        )
        body = detail.json()
        assert body["status"] == "partial"
        assert body["requirement_count"] == 1
        assert "classification agent" in body["error_message"]

    async def test_a_total_failure_is_reported_as_failed(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        await run_with(Stub(error="The provider was unreachable."), run["id"])

        detail = await document_client.get(
            f"/api/v1/requirements/runs/{run['id']}", headers=account.auth
        )
        assert detail.json()["status"] == "failed"


class TestTheCredentialFreePath:
    async def test_a_run_with_no_model_configured_still_extracts(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """The property the whole platform is built on, for this feature."""
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)

        await run_with(real_extractor(), run["id"])

        detail = await document_client.get(
            f"/api/v1/requirements/runs/{run['id']}", headers=account.auth
        )
        body = detail.json()
        assert body["status"] in ("succeeded", "partial")
        assert body["used_rules"] is True
        assert body["used_model"] is False

    async def test_the_run_says_plainly_that_no_model_read_the_prose(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)
        await run_with(real_extractor(), run["id"])

        async with session_scope() as session:
            stored = await session.get(RequirementRun, uuid.UUID(run["id"]))
            assert stored is not None
            assert stored.model_id is None

    async def test_the_extracted_requirements_are_rule_sourced(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)
        await run_with(real_extractor(), run["id"])

        body = await requirements_of(document_client, account, project_id)
        grounded = [
            item for item in body["items"] if item["status"] != RequirementStatus.UNRESOLVED.value
        ]
        assert grounded
        assert all(item["source_engine"] == RequirementSource.RULE.value for item in grounded)


class TestASecondRun:
    """A project's requirements are the current run's, not every run's.

    Found by driving the feature rather than by a test: after a second
    extraction the review screen listed REQ-010 twice — once approved, once
    freshly proposed — with nothing to say which was current. A reviewer
    working down that list approves the same sentence repeatedly and has no
    way to notice.
    """

    @pytest.fixture
    async def twice(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> tuple[Account, str, str, str]:
        account, project_id = requirements_project
        first = await start(document_client, account, project_id)
        await run_with(real_extractor(), first["id"])
        second = await start(document_client, account, project_id)
        await run_with(real_extractor(), second["id"])
        return account, project_id, first["id"], second["id"]

    async def test_the_list_shows_only_the_latest_run(
        self, document_client: AsyncClient, twice: tuple[Account, str, str, str]
    ) -> None:
        account, project_id, _, second_id = twice

        body = await requirements_of(document_client, account, project_id)

        assert body["items"]
        assert {item["run_id"] for item in body["items"]} == {second_id}
        assert body["total"] == len(body["items"])

    async def test_the_counts_agree_with_the_list(
        self, document_client: AsyncClient, twice: tuple[Account, str, str, str]
    ) -> None:
        """The filter chips count the rows below them, not twice as many."""
        account, project_id, _, _ = twice

        body = await requirements_of(document_client, account, project_id)

        assert sum(body["counts"].values()) == body["total"]

    async def test_an_earlier_run_is_still_readable_by_id(
        self, document_client: AsyncClient, twice: tuple[Account, str, str, str]
    ) -> None:
        """History is reachable — by asking for it, which is the point."""
        account, project_id, first_id, _ = twice

        body = await requirements_of(document_client, account, project_id, run_id=first_id)

        assert body["items"]
        assert {item["run_id"] for item in body["items"]} == {first_id}

    async def test_a_project_with_no_run_lists_nothing(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project

        body = await requirements_of(document_client, account, project_id)

        assert body == {"items": [], "total": 0, "counts": {}}


class TestCarryingApprovalsForward:
    """A re-extraction must not throw away every decision a reviewer made.

    Before this, running extraction again returned the whole set to
    ``proposed`` — the reviewer's afternoon, discarded because a document
    was re-uploaded. The match is on the extractor's own words, normalised
    the same way grounding and merging normalise them, so "the same
    requirement" has one definition in the codebase.
    """

    @staticmethod
    async def _approve_first(
        client: AsyncClient, account: Account, project_id: str
    ) -> dict[str, object]:
        body = await requirements_of(client, account, project_id)
        requirement = body["items"][0]
        response = await client.post(
            f"/api/v1/requirements/{requirement['id']}/approve",
            json={"note": "Checked against the contract."},
            headers=account.auth,
        )
        assert response.status_code == 200, response.text
        return response.json()

    async def test_an_approval_of_unchanged_text_is_inherited_and_marked(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """Inherited, and visibly so — nobody reviewed this one today."""
        account, project_id = requirements_project
        first = await start(document_client, account, project_id)
        await run_with(real_extractor(), first["id"])
        approved = await self._approve_first(document_client, account, project_id)

        second = await start(document_client, account, project_id)
        await run_with(real_extractor(), second["id"])

        body = await requirements_of(document_client, account, project_id)
        carried = next(
            item
            for item in body["items"]
            if normalise_for_match(item["original_statement"])
            == normalise_for_match(str(approved["original_statement"]))
        )
        assert carried["run_id"] == second["id"]
        assert carried["status"] == RequirementStatus.APPROVED.value
        assert carried["carried_from_id"] == approved["id"]
        assert carried["reviewed_at"] == approved["reviewed_at"]
        assert carried["review_note"] == approved["review_note"]

    async def test_a_rejection_carries_too(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """Re-proposing it makes the reviewer redo work they have done."""
        account, project_id = requirements_project
        first = await start(document_client, account, project_id)
        await run_with(real_extractor(), first["id"])
        body = await requirements_of(document_client, account, project_id)
        target = body["items"][0]
        await document_client.post(
            f"/api/v1/requirements/{target['id']}/reject",
            json={"note": "Out of scope for release one."},
            headers=account.auth,
        )

        second = await start(document_client, account, project_id)
        await run_with(real_extractor(), second["id"])

        again = await requirements_of(document_client, account, project_id)
        carried = next(
            item
            for item in again["items"]
            if normalise_for_match(item["original_statement"])
            == normalise_for_match(target["original_statement"])
        )
        assert carried["status"] == RequirementStatus.REJECTED.value
        assert carried["carried_from_id"] == target["id"]

    async def test_a_reworded_requirement_comes_back_proposed(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """Matching on REQ-010 would survive exactly the rewording it should not."""
        account, project_id = requirements_project
        first = await start(document_client, account, project_id)
        await run_with(real_extractor(), first["id"])
        approved = await self._approve_first(document_client, account, project_id)

        second = await start(document_client, account, project_id)
        reworded = str(approved["original_statement"]) + " Amended by the second draft."
        await run_with(
            Stub(
                candidates=[
                    RequirementCandidate(
                        statement=reworded,
                        quote=str(approved["original_statement"]),
                        source=RequirementSource.RULE,
                        external_ref=approved["external_ref"],
                    )
                ]
            ),
            second["id"],
        )

        body = await requirements_of(document_client, account, project_id)
        assert body["items"][0]["external_ref"] == approved["external_ref"]
        assert body["items"][0]["status"] == RequirementStatus.PROPOSED.value
        assert body["items"][0]["carried_from_id"] is None

    async def test_an_unresolved_entry_never_inherits_a_decision(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        """Being unsourced is a property of the run, recomputed every time."""
        account, project_id = requirements_project
        first = await start(document_client, account, project_id)
        await run_with(real_extractor(), first["id"])
        approved = await self._approve_first(document_client, account, project_id)

        second = await start(document_client, account, project_id)
        await run_with(
            Stub(
                candidates=[
                    RequirementCandidate(
                        statement=str(approved["original_statement"]),
                        # The same sentence, but quoted as something no page
                        # contains, so grounding refuses it this time.
                        quote="The platform shall waive all fees for premium merchants.",
                        source=RequirementSource.RULE,
                    )
                ]
            ),
            second["id"],
        )

        body = await requirements_of(document_client, account, project_id)
        assert body["items"][0]["status"] == RequirementStatus.UNRESOLVED.value
        assert body["items"][0]["carried_from_id"] is None

    async def test_a_first_run_carries_nothing(
        self, document_client: AsyncClient, requirements_project: tuple[Account, str]
    ) -> None:
        account, project_id = requirements_project
        run = await start(document_client, account, project_id)
        await run_with(real_extractor(), run["id"])

        body = await requirements_of(document_client, account, project_id)

        assert body["items"]
        assert all(item["carried_from_id"] is None for item in body["items"])
        assert all(item["status"] == RequirementStatus.PROPOSED.value for item in body["items"])
