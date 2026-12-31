"""Anchoring: the check that decides whether a finding is about anything.

Phase 6a's guard asked one question of every candidate. This one asks a
different question of each of four kinds, so the tests are organised the
same way — one class per kind, each containing the ways that kind can fail.

As with grounding, **the negative tests are the point**. It is easy to
accept a finding; the question is whether an invented one survives. A model
asked for gaps will find gaps, and the most dangerous output of this phase
is a confident, well-written finding about requirements that do not exist.
"""

from __future__ import annotations

import uuid

import pytest

from app.models.enums import FindingKind, FindingSeverity
from app.schemas.analysis import ProposedFinding, RequirementView
from app.schemas.extraction import SourcePage
from app.services.anchoring import (
    REASON_NO_REQUIREMENT,
    REASON_NO_TITLE,
    REASON_QUOTE_MISSING,
    REASON_QUOTE_NOT_FOUND,
    REASON_TOO_FEW_REQUIREMENTS,
    REASON_UNANCHORED_GAP,
    REASON_UNKNOWN_REQUIREMENT,
    REASON_WRONG_REQUIREMENT_COUNT,
    Anchored,
    Refused,
    anchor,
)
from app.services.grounding import PageIndex

DOCUMENT_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")

REQ_010 = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000010")
REQ_011 = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000011")
REQ_023 = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000023")
#: Belongs to another project's run. Never in the map the service builds.
FOREIGN = uuid.UUID("bbbbbbbb-0000-4000-8000-00000000ffff")

PAGE_TEXT = (
    "3. Refunds\n"
    "REQ-010 The refund window shall be thirty calendar days from the date of delivery.\n"
    "REQ-011 Refunds shall be issued to the original payment method used for the order.\n"
    "REQ-023 Passwords shall be stored using a memory-hard hashing function."
)

QUOTE_010 = "The refund window shall be thirty calendar days from the date of delivery."
QUOTE_011 = "Refunds shall be issued to the original payment method used for the order."


def view(
    requirement_id: uuid.UUID,
    *,
    ref: str | None = None,
    category: str | None = None,
) -> RequirementView:
    return RequirementView(
        requirement_id=requirement_id,
        external_ref=ref,
        statement="irrelevant to anchoring",
        kind="functional",
        category=category,
        priority="must",
        status="proposed",
    )


@pytest.fixture
def index() -> PageIndex:
    return PageIndex(
        [
            SourcePage(
                document_id=DOCUMENT_ID,
                document_filename="srs_payments.pdf",
                pagination_fidelity="exact",
                page_number=3,
                text=PAGE_TEXT,
            )
        ]
    )


@pytest.fixture
def requirements() -> dict[uuid.UUID, RequirementView]:
    return {
        REQ_010: view(REQ_010, ref="REQ-010"),
        REQ_011: view(REQ_011, ref="REQ-011"),
        REQ_023: view(REQ_023, ref="REQ-023", category="security"),
    }


def propose(kind: FindingKind, **overrides: object) -> ProposedFinding:
    defaults: dict[str, object] = {
        "kind": kind,
        "title": "Something worth a reviewer's attention",
        "detail": "A sentence or two explaining what the problem actually is.",
        "severity": FindingSeverity.MEDIUM,
    }
    defaults.update(overrides)
    return ProposedFinding(**defaults)  # type: ignore[arg-type]


def run(
    proposal: ProposedFinding,
    index: PageIndex,
    requirements: dict[uuid.UUID, RequirementView],
    *,
    categories: tuple[str, ...] = ("security",),
) -> Anchored | Refused:
    return anchor(proposal, requirements=requirements, index=index, categories=categories)


class TestEveryKind:
    """The three rules that hold regardless of what is being claimed."""

    def test_a_finding_with_no_title_is_refused(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(
            propose(FindingKind.RISK, title="  ", requirement_ids=(REQ_010,)), index, requirements
        )

        assert isinstance(result, Refused)
        assert result.reason == REASON_NO_TITLE

    def test_a_finding_with_no_detail_is_refused(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(
            propose(FindingKind.RISK, detail="", requirement_ids=(REQ_010,)), index, requirements
        )

        assert isinstance(result, Refused)
        assert result.reason == REASON_NO_TITLE

    def test_an_unknown_requirement_id_refuses_the_whole_finding(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        """Not "drop the bad id and keep the rest".

        A model that names four real requirements and one invented one has
        invented one, and the invented one is the interesting part of its
        claim. Storing the finding against the four would launder it.
        """
        result = run(
            propose(FindingKind.RISK, requirement_ids=(REQ_010, FOREIGN)), index, requirements
        )

        assert isinstance(result, Refused)
        assert result.reason == REASON_UNKNOWN_REQUIREMENT

    def test_a_requirement_from_another_run_does_not_anchor(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        """The cross-tenant case, and the obvious way to smuggle one in.

        The map the service builds holds exactly the run being analysed, so
        a real id from somewhere else is indistinguishable here from an
        invented one — which is the property we want.
        """
        result = run(propose(FindingKind.RISK, requirement_ids=(FOREIGN,)), index, requirements)

        assert isinstance(result, Refused)
        assert result.reason == REASON_UNKNOWN_REQUIREMENT

    def test_the_display_refs_come_from_the_requirements_not_the_model(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        """A near-miss identifier reads as authoritative on a screen."""
        result = run(
            propose(
                FindingKind.RISK,
                requirement_ids=(REQ_010,),
                external_refs=("REQ-9999",),
            ),
            index,
            requirements,
        )

        assert isinstance(result, Anchored)
        assert result.external_refs == ("REQ-010",)


class TestAConflict:
    """Two or more requirements, and the wording of both."""

    def test_a_grounded_conflict_between_two_requirements_anchors(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(
            propose(
                FindingKind.CONFLICT,
                requirement_ids=(REQ_010, REQ_011),
                quote=QUOTE_011,
            ),
            index,
            requirements,
        )

        assert isinstance(result, Anchored)
        assert result.requirement_ids == (REQ_010, REQ_011)
        assert result.span is not None
        assert result.span.page_number == 3

    def test_one_requirement_is_not_a_conflict(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(
            propose(FindingKind.CONFLICT, requirement_ids=(REQ_010,), quote=QUOTE_010),
            index,
            requirements,
        )

        assert isinstance(result, Refused)
        assert result.reason == REASON_TOO_FEW_REQUIREMENTS

    def test_naming_the_same_requirement_twice_is_not_two(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        """Otherwise the two-requirement rule is satisfiable by repetition."""
        result = run(
            propose(
                FindingKind.CONFLICT,
                requirement_ids=(REQ_010, REQ_010),
                quote=QUOTE_010,
            ),
            index,
            requirements,
        )

        assert isinstance(result, Refused)
        assert result.reason == REASON_TOO_FEW_REQUIREMENTS

    def test_a_conflict_without_a_quote_is_refused(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(
            propose(FindingKind.CONFLICT, requirement_ids=(REQ_010, REQ_011)),
            index,
            requirements,
        )

        assert isinstance(result, Refused)
        assert result.reason == REASON_QUOTE_MISSING

    def test_a_conflict_quoting_text_no_page_contains_is_refused(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        """The headline guard. The quote *is* the claim.

        The wording below is plausible, is about the same subject, and
        appears nowhere in the document.
        """
        result = run(
            propose(
                FindingKind.CONFLICT,
                requirement_ids=(REQ_010, REQ_011),
                quote="Refunds shall be issued to any payment method the customer selects.",
            ),
            index,
            requirements,
        )

        assert isinstance(result, Refused)
        assert result.reason == REASON_QUOTE_NOT_FOUND

    def test_one_changed_word_does_not_anchor(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(
            propose(
                FindingKind.CONFLICT,
                requirement_ids=(REQ_010, REQ_011),
                quote=QUOTE_010.replace("thirty", "sixty"),
            ),
            index,
            requirements,
        )

        assert isinstance(result, Refused)
        assert result.reason == REASON_QUOTE_NOT_FOUND


class TestAnAmbiguity:
    """Exactly one requirement, and its wording."""

    def test_a_grounded_ambiguity_anchors(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(
            propose(FindingKind.AMBIGUITY, requirement_ids=(REQ_010,), quote=QUOTE_010),
            index,
            requirements,
        )

        assert isinstance(result, Anchored)
        assert result.span is not None

    def test_an_ambiguity_about_nothing_is_refused(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(propose(FindingKind.AMBIGUITY, quote=QUOTE_010), index, requirements)

        assert isinstance(result, Refused)
        assert result.reason == REASON_WRONG_REQUIREMENT_COUNT

    def test_an_ambiguity_about_two_requirements_is_refused(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        """Two vague requirements are two findings, each actionable alone."""
        result = run(
            propose(
                FindingKind.AMBIGUITY,
                requirement_ids=(REQ_010, REQ_011),
                quote=QUOTE_010,
            ),
            index,
            requirements,
        )

        assert isinstance(result, Refused)
        assert result.reason == REASON_WRONG_REQUIREMENT_COUNT

    def test_an_ambiguity_must_quote_the_wording_it_calls_vague(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(
            propose(FindingKind.AMBIGUITY, requirement_ids=(REQ_010,)), index, requirements
        )

        assert isinstance(result, Refused)
        assert result.reason == REASON_QUOTE_MISSING


class TestARisk:
    """A judgement about at least one requirement."""

    def test_a_risk_against_one_requirement_anchors_without_a_quote(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(
            propose(FindingKind.RISK, requirement_ids=(REQ_023,), category="security"),
            index,
            requirements,
        )

        assert isinstance(result, Anchored)
        assert result.span is None
        assert result.dropped_quote is False

    def test_a_risk_about_no_requirement_is_refused(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        """A risk with nothing to point at is an opinion about the industry."""
        result = run(propose(FindingKind.RISK), index, requirements)

        assert isinstance(result, Refused)
        assert result.reason == REASON_NO_REQUIREMENT

    def test_an_unverifiable_quote_is_dropped_and_the_risk_survives(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        """The one lenient path, and it stores nothing unverified.

        The risk's content is the judgement, and it is anchored to a real
        requirement the reviewer can read. Only the paraphrase is lost.
        """
        result = run(
            propose(
                FindingKind.RISK,
                requirement_ids=(REQ_023,),
                quote="Passwords are hashed, roughly speaking, with something slow.",
            ),
            index,
            requirements,
        )

        assert isinstance(result, Anchored)
        assert result.span is None
        assert result.dropped_quote is True

    def test_a_verifiable_quote_is_kept(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(
            propose(FindingKind.RISK, requirement_ids=(REQ_010,), quote=QUOTE_010),
            index,
            requirements,
        )

        assert isinstance(result, Anchored)
        assert result.span is not None
        assert result.dropped_quote is False


class TestAGap:
    """The one finding whose entire content is an absence."""

    def test_a_gap_beside_a_real_requirement_anchors(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(
            propose(
                FindingKind.GAP,
                requirement_ids=(REQ_010,),
                title="Nothing says what happens when a refund fails",
            ),
            index,
            requirements,
        )

        assert isinstance(result, Anchored)
        assert result.span is None

    def test_a_gap_in_a_category_this_run_uses_anchors(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(propose(FindingKind.GAP, scope="security"), index, requirements)

        assert isinstance(result, Anchored)

    def test_the_scope_comparison_ignores_case_and_spacing(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(propose(FindingKind.GAP, scope="  Security "), index, requirements)

        assert isinstance(result, Anchored)

    def test_a_gap_in_a_subject_the_project_never_raises_is_refused(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        """The free-text channel, closed.

        "This payments platform is missing a flight-booking module" is
        unfalsifiable, reads as insight, and must not reach the database.
        """
        result = run(propose(FindingKind.GAP, scope="flight booking"), index, requirements)

        assert isinstance(result, Refused)
        assert result.reason == REASON_UNANCHORED_GAP

    def test_a_gap_with_neither_anchor_is_refused(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        result = run(propose(FindingKind.GAP), index, requirements)

        assert isinstance(result, Refused)
        assert result.reason == REASON_UNANCHORED_GAP

    def test_a_scope_matching_nothing_still_passes_when_a_requirement_is_named(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        """Either anchor is enough; the gap is tied to something real."""
        result = run(
            propose(FindingKind.GAP, requirement_ids=(REQ_011,), scope="invoicing"),
            index,
            requirements,
        )

        assert isinstance(result, Anchored)

    def test_an_empty_category_vocabulary_refuses_a_scope_only_gap(
        self, index: PageIndex, requirements: dict[uuid.UUID, RequirementView]
    ) -> None:
        """A run whose requirements carry no categories has no vocabulary."""
        result = run(propose(FindingKind.GAP, scope="security"), index, requirements, categories=())

        assert isinstance(result, Refused)
        assert result.reason == REASON_UNANCHORED_GAP
