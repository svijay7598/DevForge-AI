"""Requirement analysis, end to end against a real Postgres.

Five claims only a live stack can settle.

**Anchored, or it is not a finding.** A proposal naming a requirement that
is not in the run being analysed is refused and counted, not stored against
the requirements it did name correctly. A conflict quoting wording no page
contains is refused the same way. This is the claim the phase rests on and
it gets the most coverage here.

**It works with no credentials.** Every test runs against the mock
provider. With no reasoning model configured the run says so rather than
reporting an empty, reassuring finding list — "0 findings" on a
specification nothing has read is the failure this phase is about.

**It is tenant-isolated.** Four new tables and a new SQL path, so they get
the treatment ADR-0008 requires of every other one: a second organisation
retrieves nothing, including for ids it somehow already knows.

**Review means something.** Dismissing records a decision rather than
deleting evidence of one, answering a question writes nothing but the
answer, and promoting is a separate act that produces a ``proposed``
requirement marked ``human``.

**Permission is real.** ``requirement:analyse`` is separate from
``requirement:extract`` because it spends model calls, and a viewer has
neither.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.database.session import session_scope
from app.models.enums import FindingKind, FindingSeverity, RequirementSource
from app.models.finding import AnalysisRun, Finding, FindingRequirement
from app.schemas.analysis import ProposedQuestion
from tests.integration.analysis_helpers import (
    StubAnalyst,
    analyse_with,
    extract,
    finding,
    findings_of,
    outcome,
    questions_of,
    run_analysis,
    start_analysis,
)
from tests.integration.helpers import (
    Account,
    create_project,
    headers_for,
    join_organization,
    register,
)
from tests.integration.requirement_helpers import upload

pytestmark = pytest.mark.integration

#: Wording that is in the fixture document, so a conflict quoting it
#: grounds. Taken from the same SRS the extraction tests read.
UNQUOTABLE = "The system shall telepathically determine the customer's preferred refund currency."


def conflict_between(payload, quote: str | None = None):  # type: ignore[no-untyped-def]
    """A conflict between the first two requirements the service assembled."""
    first, second = payload.requirements[0], payload.requirements[1]
    return finding(
        FindingKind.CONFLICT,
        title="Two requirements disagree about refunds",
        requirement_ids=(first.requirement_id, second.requirement_id),
        quote=quote if quote is not None else first.statement,
        severity=FindingSeverity.HIGH,
    )


# -------------------------------------------------------------- the run


class TestStartingARun:
    async def test_a_run_is_accepted_and_points_at_the_extraction_it_reads(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, extraction_id = extracted_project

        run = await start_analysis(document_client, account, project_id)

        assert run["status"] == "queued"
        assert run["requirement_run_id"] == extraction_id
        assert run["requirement_count"] > 0

    async def test_a_project_with_no_extraction_is_refused(
        self, document_client: AsyncClient
    ) -> None:
        """ "Never extracted" and "extracted nothing" need different actions."""
        account = await register(
            document_client, email="noextract@harrier.example.com", organization_name="Blank"
        )
        created = await create_project(document_client, account, "Nothing Here")

        response = await document_client.post(
            f"/api/v1/projects/{created['id']}/analysis/runs", headers=account.auth
        )

        assert response.status_code == 422
        assert "no completed requirement extraction" in response.json()["detail"]

    async def test_a_second_concurrent_run_is_refused(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = extracted_project
        await start_analysis(document_client, account, project_id)

        response = await document_client.post(
            f"/api/v1/projects/{project_id}/analysis/runs", headers=account.auth
        )

        assert response.status_code == 409

    async def test_the_analyst_is_given_the_extraction_s_requirements(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = extracted_project
        analyst = StubAnalyst()

        await run_analysis(document_client, account, project_id, analyst)

        assert analyst.payload is not None
        assert analyst.payload.requirements
        assert all(view.statement for view in analyst.payload.requirements)
        # The vocabulary a gap may claim an absence from comes from the
        # requirements themselves, never from the analyst.
        assert set(analyst.payload.categories) <= {
            view.category for view in analyst.payload.requirements if view.category
        }


# ----------------------------------------------------------- the guard


class TestTheAnchoringGuard:
    """The rule the phase turns on."""

    async def test_a_finding_naming_an_unknown_requirement_is_refused_and_counted(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = extracted_project
        invented = uuid.uuid4()
        analyst = StubAnalyst(
            lambda payload: outcome(
                finding(
                    FindingKind.RISK,
                    title="A risk about a requirement that does not exist",
                    requirement_ids=(invented,),
                )
            )
        )

        run = await run_analysis(document_client, account, project_id, analyst)

        assert run["finding_count"] == 0
        assert run["unanchored_count"] == 1
        assert (await findings_of(document_client, account, run["id"]))["items"] == []

    async def test_a_finding_naming_another_tenant_s_requirement_is_refused(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """The obvious way to smuggle a finding across a tenant boundary."""
        account, project_id, _ = extracted_project

        stranger = await register(
            document_client, email="stranger@osprey.example.com", organization_name="Osprey"
        )
        other = await create_project(document_client, stranger, "Someone Else's Platform")
        await upload(document_client, stranger, other["id"])
        await extract(document_client, stranger, other["id"])
        theirs = await document_client.get(
            f"/api/v1/projects/{other['id']}/requirements", headers=stranger.auth
        )
        foreign_id = uuid.UUID(theirs.json()["items"][0]["id"])

        analyst = StubAnalyst(
            lambda payload: outcome(
                finding(
                    FindingKind.RISK,
                    title="A risk about another organisation's requirement",
                    requirement_ids=(payload.requirements[0].requirement_id, foreign_id),
                )
            )
        )
        run = await run_analysis(document_client, account, project_id, analyst)

        assert run["finding_count"] == 0
        assert run["unanchored_count"] == 1

    async def test_a_conflict_whose_quote_is_in_no_page_is_refused(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """A claim about wording, about wording the documents do not contain."""
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(lambda payload: outcome(conflict_between(payload, UNQUOTABLE)))

        run = await run_analysis(document_client, account, project_id, analyst)

        assert run["finding_count"] == 0
        assert run["unanchored_count"] == 1

    async def test_a_conflict_quoting_the_document_survives_with_its_span(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(lambda payload: outcome(conflict_between(payload)))

        run = await run_analysis(document_client, account, project_id, analyst)
        listing = await findings_of(document_client, account, run["id"])

        assert run["finding_count"] == 1
        assert run["unanchored_count"] == 0
        item = listing["items"][0]
        assert item["is_grounded"] is True
        assert item["quote"]
        assert item["document_id"] is not None
        assert item["page_start"] is not None
        assert len(item["anchors"]) == 2

    async def test_anchors_are_ordered_by_the_reference_a_reviewer_reads(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """Found by driving the page, not by a test.

        Anchors used to be ordered by their primary key, which is a random
        UUID, so a conflict read "About REQ-012, REQ-011" on one load and
        the other way on the next. Nothing was wrong with the data; the
        screen just could not be relied on to say the same thing twice.
        """
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(
            lambda payload: outcome(
                finding(
                    FindingKind.CONFLICT,
                    title="A conflict named in reverse order",
                    # Deliberately back to front.
                    requirement_ids=(
                        payload.requirements[1].requirement_id,
                        payload.requirements[0].requirement_id,
                    ),
                    quote=payload.requirements[0].statement,
                )
            )
        )

        run = await run_analysis(document_client, account, project_id, analyst)
        item = (await findings_of(document_client, account, run["id"]))["items"][0]

        refs = [anchor["external_ref"] for anchor in item["anchors"]]
        assert refs == sorted(refs)

    async def test_a_displayed_reference_comes_from_the_requirement_not_the_model(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """A near-miss identifier reads as authoritative on a screen."""
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(
            lambda payload: outcome(
                finding(
                    FindingKind.RISK,
                    title="A risk whose references the model mislabelled",
                    requirement_ids=(payload.requirements[0].requirement_id,),
                    external_refs=("REQ-999",),
                )
            )
        )

        run = await run_analysis(document_client, account, project_id, analyst)
        item = (await findings_of(document_client, account, run["id"]))["items"][0]

        assert item["anchors"][0]["external_ref"] != "REQ-999"

    async def test_a_gap_about_a_subject_the_project_never_raises_is_refused(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """Otherwise a gap is a free-text channel into the database."""
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(
            lambda payload: outcome(
                finding(
                    FindingKind.GAP,
                    title="This payments platform is missing a flight-booking module",
                    scope="flight booking",
                )
            )
        )

        run = await run_analysis(document_client, account, project_id, analyst)

        assert run["finding_count"] == 0
        assert run["unanchored_count"] == 1

    async def test_a_gap_beside_a_real_requirement_survives_without_a_quote(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """A gap is an absence. Demanding a quote would suppress every real one."""
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(
            lambda payload: outcome(
                finding(
                    FindingKind.GAP,
                    title="Nothing says what happens when a refund fails",
                    requirement_ids=(payload.requirements[0].requirement_id,),
                )
            )
        )

        run = await run_analysis(document_client, account, project_id, analyst)
        item = (await findings_of(document_client, account, run["id"]))["items"][0]

        assert run["finding_count"] == 1
        assert item["is_grounded"] is False
        assert item["quote"] is None

    async def test_no_anchor_row_is_written_for_a_refused_finding(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """The refusal must leave nothing behind, not merely hide the finding."""
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(
            lambda payload: outcome(
                finding(
                    FindingKind.CONFLICT,
                    title="A conflict with one real requirement and one invented",
                    requirement_ids=(payload.requirements[0].requirement_id, uuid.uuid4()),
                    quote=payload.requirements[0].statement,
                )
            )
        )

        run = await run_analysis(document_client, account, project_id, analyst)

        async with session_scope() as session:
            findings = await session.scalar(
                select(func.count())
                .select_from(Finding)
                .where(Finding.run_id == uuid.UUID(run["id"]))
            )
            anchors = await session.scalar(select(func.count()).select_from(FindingRequirement))
        assert findings == 0
        assert anchors == 0


# ------------------------------------------------------ no credentials


class TestWithNoCredentials:
    async def test_the_real_analyst_reports_that_nothing_read_the_requirements(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """Zero findings from a stand-in must not read as a clean bill of health."""
        from app.agents.requirements.analyst import AgentRequirementAnalyst

        account, project_id, _ = extracted_project

        run = await run_analysis(document_client, account, project_id, AgentRequirementAnalyst())

        assert run["finding_count"] == 0
        assert run["status"] == "failed"
        assert "No reasoning model is configured" in (run["error_message"] or "")
        assert (run["model_id"] or "").startswith("mock:")

    async def test_a_partial_run_keeps_what_it_produced(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """One agent failing must not discard the other's findings."""
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(
            lambda payload: outcome(
                finding(
                    FindingKind.RISK,
                    title="A risk the risk agent did find",
                    requirement_ids=(payload.requirements[0].requirement_id,),
                ),
                error="The gap analysis agent did not complete.",
            )
        )

        run = await run_analysis(document_client, account, project_id, analyst)

        assert run["status"] == "partial"
        assert run["finding_count"] == 1
        assert run["error_message"]


# --------------------------------------------------------------- review


class TestReviewingAFinding:
    async def test_a_dismissed_finding_is_marked_rather_than_deleted(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """A run whose findings were mostly wrong is worth knowing about."""
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(lambda payload: outcome(conflict_between(payload)))
        run = await run_analysis(document_client, account, project_id, analyst)
        item = (await findings_of(document_client, account, run["id"]))["items"][0]

        response = await document_client.post(
            f"/api/v1/analysis/findings/{item['id']}/dismiss",
            json={"note": "Both requirements are about different flows."},
            headers=account.auth,
        )

        assert response.status_code == 200
        assert response.json()["status"] == "dismissed"
        assert response.json()["review_note"]
        listing = await findings_of(document_client, account, run["id"])
        assert listing["total"] == 1
        assert listing["counts_by_status"]["dismissed"] == 1

    async def test_an_accepted_finding_records_who_and_when(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(lambda payload: outcome(conflict_between(payload)))
        run = await run_analysis(document_client, account, project_id, analyst)
        item = (await findings_of(document_client, account, run["id"]))["items"][0]

        response = await document_client.post(
            f"/api/v1/analysis/findings/{item['id']}/accept",
            json={},
            headers=account.auth,
        )

        assert response.status_code == 200
        assert response.json()["status"] == "accepted"
        assert response.json()["reviewed_at"] is not None

    async def test_findings_can_be_filtered_by_kind(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(
            lambda payload: outcome(
                conflict_between(payload),
                finding(
                    FindingKind.RISK,
                    title="A risk as well",
                    requirement_ids=(payload.requirements[0].requirement_id,),
                ),
            )
        )
        run = await run_analysis(document_client, account, project_id, analyst)

        only_risks = await findings_of(document_client, account, run["id"], kind="risk")

        assert only_risks["total"] == 1
        assert only_risks["items"][0]["kind"] == "risk"
        assert only_risks["counts_by_kind"] == {"conflict": 1, "risk": 1}


# ------------------------------------------------------------ questions


class TestClarificationQuestions:
    @staticmethod
    def _asking(payload):  # type: ignore[no-untyped-def]
        return outcome(
            questions=(
                ProposedQuestion(
                    question="Which currencies must refunds be issued in?",
                    why_it_matters="Rounding and fees differ per currency.",
                    requirement_id=payload.requirements[0].requirement_id,
                ),
            )
        )

    async def test_a_question_is_recorded_with_its_anchor(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = extracted_project
        run = await run_analysis(document_client, account, project_id, StubAnalyst(self._asking))

        listing = await questions_of(document_client, account, run["id"])

        assert run["question_count"] == 1
        assert listing["items"][0]["status"] == "open"
        assert listing["items"][0]["requirement_id"] is not None

    async def test_a_question_anchored_to_nothing_real_keeps_the_question(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """A question stands on its words; a finding stands on its anchor."""
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(
            lambda payload: outcome(
                questions=(
                    ProposedQuestion(
                        question="Who signs off a refund over ten thousand?",
                        requirement_id=uuid.uuid4(),
                    ),
                )
            )
        )

        run = await run_analysis(document_client, account, project_id, analyst)
        listing = await questions_of(document_client, account, run["id"])

        assert run["question_count"] == 1
        assert listing["items"][0]["requirement_id"] is None

    async def test_the_question_total_comes_from_the_run_not_the_page(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """A `total` that is really a page length stops being true silently."""
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(
            lambda payload: outcome(
                questions=(
                    ProposedQuestion(question="Which currencies?"),
                    ProposedQuestion(question="Who signs off above ten thousand?"),
                )
            )
        )
        run = await run_analysis(document_client, account, project_id, analyst)

        page = await questions_of(document_client, account, run["id"], limit=1)

        assert len(page["items"]) == 1
        assert page["total"] == 2
        assert page["counts"] == {"open": 2}

    async def test_answering_writes_the_answer_and_nothing_else(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """In particular it does not create a requirement."""
        account, project_id, _ = extracted_project
        run = await run_analysis(document_client, account, project_id, StubAnalyst(self._asking))
        question = (await questions_of(document_client, account, run["id"]))["items"][0]
        before = await document_client.get(
            f"/api/v1/projects/{project_id}/requirements", headers=account.auth
        )

        response = await document_client.post(
            f"/api/v1/analysis/questions/{question['id']}/answer",
            json={"answer": "GBP and EUR only, for the first release."},
            headers=account.auth,
        )

        assert response.status_code == 200
        assert response.json()["status"] == "answered"
        assert response.json()["answered_at"] is not None
        assert response.json()["promoted_requirement_id"] is None
        after = await document_client.get(
            f"/api/v1/projects/{project_id}/requirements", headers=account.auth
        )
        assert after.json()["total"] == before.json()["total"]

    async def test_an_unanswered_question_cannot_be_promoted(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = extracted_project
        run = await run_analysis(document_client, account, project_id, StubAnalyst(self._asking))
        question = (await questions_of(document_client, account, run["id"]))["items"][0]

        response = await document_client.post(
            f"/api/v1/analysis/questions/{question['id']}/promote",
            json={},
            headers=account.auth,
        )

        assert response.status_code == 422
        assert "no answer yet" in response.json()["detail"]

    async def test_a_promoted_answer_is_proposed_and_marked_human(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """The only requirement with no document behind it, and it says so."""
        account, project_id, _ = extracted_project
        run = await run_analysis(document_client, account, project_id, StubAnalyst(self._asking))
        question = (await questions_of(document_client, account, run["id"]))["items"][0]
        await document_client.post(
            f"/api/v1/analysis/questions/{question['id']}/answer",
            json={"answer": "GBP and EUR only, for the first release."},
            headers=account.auth,
        )

        response = await document_client.post(
            f"/api/v1/analysis/questions/{question['id']}/promote",
            json={},
            headers=account.auth,
        )

        assert response.status_code == 201, response.text
        created = response.json()
        assert created["status"] == "proposed"
        assert created["source_engine"] == RequirementSource.HUMAN.value
        assert created["evidence"] == []
        assert created["statement"] == "GBP and EUR only, for the first release."

    async def test_a_promoted_requirement_can_be_approved_without_evidence(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """A person's name is provenance too — see ADR-0017."""
        account, project_id, _ = extracted_project
        run = await run_analysis(document_client, account, project_id, StubAnalyst(self._asking))
        question = (await questions_of(document_client, account, run["id"]))["items"][0]
        await document_client.post(
            f"/api/v1/analysis/questions/{question['id']}/answer",
            json={"answer": "GBP and EUR only, for the first release."},
            headers=account.auth,
        )
        created = await document_client.post(
            f"/api/v1/analysis/questions/{question['id']}/promote",
            json={},
            headers=account.auth,
        )

        approved = await document_client.post(
            f"/api/v1/requirements/{created.json()['id']}/approve",
            json={},
            headers=account.auth,
        )

        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "approved"

    async def test_promoting_twice_is_refused(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = extracted_project
        run = await run_analysis(document_client, account, project_id, StubAnalyst(self._asking))
        question = (await questions_of(document_client, account, run["id"]))["items"][0]
        await document_client.post(
            f"/api/v1/analysis/questions/{question['id']}/answer",
            json={"answer": "GBP and EUR only."},
            headers=account.auth,
        )
        await document_client.post(
            f"/api/v1/analysis/questions/{question['id']}/promote",
            json={},
            headers=account.auth,
        )

        again = await document_client.post(
            f"/api/v1/analysis/questions/{question['id']}/promote",
            json={},
            headers=account.auth,
        )

        assert again.status_code == 422


# ------------------------------------------------------------ isolation


class TestTenantIsolation:
    async def test_another_organisation_sees_none_of_this(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """Ids it somehow already knows are still worth nothing to it."""
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(lambda payload: outcome(conflict_between(payload)))
        run = await run_analysis(document_client, account, project_id, analyst)
        item = (await findings_of(document_client, account, run["id"]))["items"][0]

        stranger = await register(
            document_client, email="nosey@kestrel.example.com", organization_name="Kestrel"
        )

        assert (
            await document_client.get(f"/api/v1/analysis/runs/{run['id']}", headers=stranger.auth)
        ).status_code == 404
        assert (
            await document_client.get(
                f"/api/v1/analysis/runs/{run['id']}/findings", headers=stranger.auth
            )
        ).status_code == 404
        assert (
            await document_client.post(
                f"/api/v1/analysis/findings/{item['id']}/dismiss",
                json={},
                headers=stranger.auth,
            )
        ).status_code == 404


class TestPermission:
    @pytest.fixture
    async def with_viewer(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> tuple[Account, Account, str]:
        owner, project_id, _ = extracted_project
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

    async def test_a_viewer_may_not_start_a_run(
        self, document_client: AsyncClient, with_viewer: tuple[Account, Account, str]
    ) -> None:
        """Analysis spends model calls, which is why it is its own permission."""
        owner, viewer, project_id = with_viewer

        response = await document_client.post(
            f"/api/v1/projects/{project_id}/analysis/runs",
            headers=headers_for(viewer, owner.organization_id),
        )

        assert response.status_code == 403, response.text

    async def test_a_viewer_may_read_findings(
        self, document_client: AsyncClient, with_viewer: tuple[Account, Account, str]
    ) -> None:
        owner, viewer, project_id = with_viewer
        analyst = StubAnalyst(lambda payload: outcome(conflict_between(payload)))
        run = await run_analysis(document_client, owner, project_id, analyst)

        response = await document_client.get(
            f"/api/v1/analysis/runs/{run['id']}/findings",
            headers=headers_for(viewer, owner.organization_id),
        )

        assert response.status_code == 200, response.text
        assert response.json()["total"] == 1

    async def test_a_viewer_may_not_dismiss_a_finding(
        self, document_client: AsyncClient, with_viewer: tuple[Account, Account, str]
    ) -> None:
        owner, viewer, project_id = with_viewer
        analyst = StubAnalyst(lambda payload: outcome(conflict_between(payload)))
        run = await run_analysis(document_client, owner, project_id, analyst)
        item = (await findings_of(document_client, owner, run["id"]))["items"][0]

        response = await document_client.post(
            f"/api/v1/analysis/findings/{item['id']}/dismiss",
            json={},
            headers=headers_for(viewer, owner.organization_id),
        )

        assert response.status_code == 403, response.text

    async def test_a_viewer_may_not_answer_a_question(
        self, document_client: AsyncClient, with_viewer: tuple[Account, Account, str]
    ) -> None:
        owner, viewer, project_id = with_viewer
        analyst = StubAnalyst(
            lambda payload: outcome(questions=(ProposedQuestion(question="Which currencies?"),))
        )
        run = await run_analysis(document_client, owner, project_id, analyst)
        question = (await questions_of(document_client, owner, run["id"]))["items"][0]

        response = await document_client.post(
            f"/api/v1/analysis/questions/{question['id']}/answer",
            json={"answer": "All of them."},
            headers=headers_for(viewer, owner.organization_id),
        )

        assert response.status_code == 403, response.text


class TestADeliveredTwiceRun:
    async def test_a_redelivered_analysis_task_is_a_no_op(
        self, document_client: AsyncClient, extracted_project: tuple[Account, str, str]
    ) -> None:
        """The broker has no acknowledgement, so this happens."""
        account, project_id, _ = extracted_project
        analyst = StubAnalyst(lambda payload: outcome(conflict_between(payload)))
        run = await run_analysis(document_client, account, project_id, analyst)

        await analyse_with(analyst, run["id"])

        after = await document_client.get(
            f"/api/v1/analysis/runs/{run['id']}", headers=account.auth
        )
        assert after.json()["finding_count"] == 1
        async with session_scope() as session:
            total = await session.scalar(
                select(func.count())
                .select_from(Finding)
                .where(Finding.run_id == uuid.UUID(run["id"]))
            )
            runs = await session.scalar(
                select(func.count())
                .select_from(AnalysisRun)
                .where(AnalysisRun.project_id == uuid.UUID(project_id))
            )
        assert total == 1
        assert runs == 1
