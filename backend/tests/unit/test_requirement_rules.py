"""The deterministic requirement extractor.

These are the tests that make the claim "this works with no credentials"
mean something. Everything here runs with no model, no network and no
database, and asserts on exact offsets — because the offsets are what let a
requirement be grounded, and a requirement that cannot be grounded is not
stored.

The sample text is written in the conventions the project's own corpus uses,
including the two statements the live SRS fixture contains verbatim.
"""

from __future__ import annotations

import uuid

import pytest

from app.agents.requirements.rules import (
    MAX_STATEMENT_CHARS,
    MIN_STATEMENT_CHARS,
    extract_candidates,
)
from app.models.enums import RequirementKind, RequirementPriority, RequirementSource
from app.schemas.extraction import SourcePage

DOCUMENT_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")

SPECIFICATION = """REFUNDS, CANCELLATIONS AND DISPUTES

3. Refunds
REQ-010 The refund window shall be thirty calendar days from the date of delivery.
REQ-013 The platform shall notify the merchant within one business day of a dispute.
NFR-004 The checkout service shall respond within 400 ms at the 95th percentile.
BR-002 A refund may be issued only where REQ-010 is satisfied.
The settlement fee shall be TBD pending commercial agreement.
This section describes the refund process in general terms.
"""


def page(text: str = SPECIFICATION, *, number: int = 3) -> SourcePage:
    return SourcePage(
        document_id=DOCUMENT_ID,
        document_filename="srs_payments.pdf",
        pagination_fidelity="exact",
        page_number=number,
        text=text,
    )


def by_ref(candidates: list, reference: str):  # type: ignore[no-untyped-def]
    found = [item for item in candidates if item.external_ref == reference]
    assert found, f"{reference} was not extracted"
    return found[0]


class TestWhatIsFound:
    def test_a_labelled_requirement_is_extracted(self) -> None:
        candidates, _ = extract_candidates([page()])

        requirement = by_ref(candidates, "REQ-010")
        assert "thirty calendar days" in requirement.statement
        assert requirement.priority is RequirementPriority.MUST
        assert requirement.source is RequirementSource.RULE

    def test_a_descriptive_sentence_is_not_a_requirement(self) -> None:
        """ "This section describes..." places no obligation on anyone."""
        candidates, _ = extract_candidates([page()])

        statements = " ".join(item.statement for item in candidates)
        assert "describes the refund process" not in statements

    def test_a_cross_reference_alone_is_not_a_requirement(self) -> None:
        candidates, _ = extract_candidates(
            [page("See REQ-010 for the refund window and REQ-013 for notifications.")]
        )

        assert candidates == []

    def test_nothing_is_found_in_a_document_with_no_requirements(self) -> None:
        """The empty answer, which must stay empty.

        A document about nothing in particular must produce no requirements
        at all. An extractor that finds something here is an extractor that
        will find something in any document.
        """
        prose = (
            "The team met on Tuesday to discuss the quarter. "
            "Attendance was good and the coffee was acceptable. "
            "A further meeting was pencilled in for the following month."
        )

        candidates, unresolved = extract_candidates([page(prose)])

        assert candidates == []
        assert unresolved == []


class TestClassification:
    def test_an_nfr_prefix_classifies_the_requirement(self) -> None:
        candidates, _ = extract_candidates([page()])

        assert by_ref(candidates, "NFR-004").kind is RequirementKind.NON_FUNCTIONAL

    def test_a_business_rule_prefix_classifies_the_requirement(self) -> None:
        candidates, _ = extract_candidates([page()])

        assert by_ref(candidates, "BR-002").kind is RequirementKind.BUSINESS_RULE

    def test_a_quality_attribute_is_recognised_without_a_prefix(self) -> None:
        candidates, _ = extract_candidates(
            [page("The system shall encrypt all cardholder data at rest.")]
        )

        assert candidates[0].kind is RequirementKind.NON_FUNCTIONAL
        assert candidates[0].category == "security"

    def test_a_plain_obligation_is_functional(self) -> None:
        candidates, _ = extract_candidates(
            [page("The system shall send a confirmation email to the customer.")]
        )

        assert candidates[0].kind is RequirementKind.FUNCTIONAL

    @pytest.mark.parametrize(
        ("sentence", "expected"),
        [
            ("REQ-030 The system shall record every refund request.", RequirementPriority.MUST),
            ("REQ-030 The system must record every refund request.", RequirementPriority.MUST),
            (
                "REQ-030 The system should record every refund request.",
                RequirementPriority.SHOULD,
            ),
            ("REQ-030 The system may record every refund request.", RequirementPriority.COULD),
            (
                "REQ-030 Partial refunds will not be supported in this release.",
                RequirementPriority.WONT,
            ),
        ],
    )
    def test_priority_follows_the_modal_verb(
        self, sentence: str, expected: RequirementPriority
    ) -> None:
        """Labelled, so the weak-modal rule below does not apply."""
        candidates, _ = extract_candidates([page(sentence)])

        assert candidates[0].priority is expected


class TestWeakModals:
    """An unlabelled sentence needs a real obligation to count.

    The sentence below is from the live SRS fixture's introduction. It
    describes the document, not the system, and "may" is the only modal in
    it. Before this rule it was extracted as a requirement -- the one false
    positive the eval harness found.
    """

    DESCRIPTIVE = (
        "Every requirement in this document carries a stable REQ identifier "
        "and may be referenced from the traceability matrix."
    )

    def test_an_unlabelled_permission_is_not_a_requirement(self) -> None:
        candidates, _ = extract_candidates([page(self.DESCRIPTIVE)])

        assert candidates == []

    def test_a_labelled_permission_is_still_a_requirement(self) -> None:
        """A document that means it numbers it."""
        candidates, _ = extract_candidates([page(f"REQ-031 {self.DESCRIPTIVE}")])

        assert len(candidates) == 1
        assert candidates[0].priority is RequirementPriority.COULD

    def test_an_unlabelled_obligation_is_still_a_requirement(self) -> None:
        """Continuation sentences carry real obligations and must survive."""
        candidates, _ = extract_candidates(
            [page("A refund requested after the window has closed shall be rejected.")]
        )

        assert len(candidates) == 1
        assert candidates[0].external_ref is None


class TestProvenance:
    def test_the_locator_points_at_the_real_text(self) -> None:
        """The offsets must slice the sentence back out of the page.

        This is the whole contract between the rule engine and grounding.
        If it fails, every rule-found requirement silently becomes
        unresolved.
        """
        source = page()
        candidates, _ = extract_candidates([source])

        for candidate in candidates:
            locator = candidate.locator
            assert locator is not None
            sliced = source.text[locator.char_start : locator.char_end]
            assert sliced == candidate.quote

    def test_the_locator_names_the_document_and_page(self) -> None:
        candidates, _ = extract_candidates([page(number=7)])

        locator = by_ref(candidates, "REQ-010").locator
        assert locator is not None
        assert locator.document_id == DOCUMENT_ID
        assert locator.page_number == 7

    def test_the_quote_is_verbatim_including_its_whitespace(self) -> None:
        text = "REQ-010 The refund window shall be\nthirty calendar days from delivery."
        candidates, _ = extract_candidates([page(text)])

        assert "\n" in candidates[0].quote
        # The statement is the tidied form; the quote is not.
        assert "\n" not in candidates[0].statement


class TestDependencies:
    def test_a_referenced_requirement_is_recorded(self) -> None:
        candidates, _ = extract_candidates([page()])

        assert by_ref(candidates, "BR-002").dependencies == ("REQ-010",)

    def test_a_requirement_does_not_depend_on_itself(self) -> None:
        candidates, _ = extract_candidates(
            [page("REQ-010 The refund window shall be thirty calendar days, per REQ-010.")]
        )

        assert candidates[0].dependencies == ()


class TestUnresolved:
    def test_an_undecided_value_is_reported_not_invented(self) -> None:
        """The failure this whole phase is arranged to prevent.

        The document raises an obligation and then declines to state it. A
        requirement engine that fills in a number here has invented a
        commercial term.
        """
        _, unresolved = extract_candidates([page()])

        assert len(unresolved) == 1
        assert "settlement fee" in unresolved[0].note
        assert "TBD" in unresolved[0].reason

    def test_an_undecided_statement_is_not_also_a_requirement(self) -> None:
        candidates, _ = extract_candidates([page()])

        assert all("settlement fee" not in item.statement for item in candidates)

    def test_the_unresolved_item_keeps_its_page(self) -> None:
        _, unresolved = extract_candidates([page(number=4)])

        assert unresolved[0].page_number == 4
        assert unresolved[0].document_id == DOCUMENT_ID


class TestBounds:
    def test_a_fragment_too_short_to_implement_is_skipped(self) -> None:
        candidates, _ = extract_candidates([page("Shall apply.")])

        assert candidates == []
        assert len("Shall apply.") < MIN_STATEMENT_CHARS

    def test_a_whole_paragraph_is_not_stored_as_one_requirement(self) -> None:
        runaway = "The system shall " + ("handle many things " * 200)
        assert len(runaway) > MAX_STATEMENT_CHARS

        candidates, _ = extract_candidates([page(runaway)])

        assert candidates == []


class TestDeterminism:
    def test_the_same_pages_give_the_same_result(self) -> None:
        """What lets the eval harness put a number on this engine."""
        first, first_unresolved = extract_candidates([page()])
        second, second_unresolved = extract_candidates([page()])

        assert [item.statement for item in first] == [item.statement for item in second]
        assert [item.locator for item in first] == [item.locator for item in second]
        assert len(first_unresolved) == len(second_unresolved)

    def test_pages_are_read_in_the_order_given(self) -> None:
        pages = [
            page("REQ-001 The system shall accept payments by card.", number=1),
            page("REQ-002 The system shall accept payments by transfer.", number=2),
        ]

        candidates, _ = extract_candidates(pages)

        assert [item.external_ref for item in candidates] == ["REQ-001", "REQ-002"]
