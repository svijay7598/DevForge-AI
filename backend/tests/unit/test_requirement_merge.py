"""Combining two engines' findings without either one lying.

The merge is where a model's output gets the most leverage, so it is where
the fabrication guards live. Three in particular are pinned here:

* a model's identifier is accepted only if the quote contains it — a neat
  ``REQ-017`` that no document ever assigned is the most convincing
  fabrication this system could emit;
* the same applies to dependencies;
* a document's own prefix outranks a model's classification, because
  ``NFR-004`` is the author saying what kind of requirement it is.
"""

from __future__ import annotations

import uuid

from app.agents.requirements.merge import apply_analysis, merge_candidates, unmatched_analysis
from app.agents.requirements.schemas import AnalysedRequirement, RequirementAnalysis
from app.models.enums import RequirementKind, RequirementPriority, RequirementSource
from app.schemas.extraction import RequirementCandidate, SourceLocator

REFUND = "REQ-010 The refund window shall be thirty calendar days from the date of delivery."
CHECKOUT = "NFR-004 The checkout service shall respond within 400 ms at the 95th percentile."
NOVEL = "The platform shall retain dispute evidence for seven years."

LOCATOR = SourceLocator(
    document_id=uuid.UUID("44444444-4444-4444-8444-444444444444"),
    page_number=3,
    char_start=10,
    char_end=10 + len(REFUND),
)


def rule(
    quote: str = REFUND,
    *,
    reference: str | None = "REQ-010",
    kind: RequirementKind = RequirementKind.FUNCTIONAL,
    priority: RequirementPriority = RequirementPriority.MUST,
    dependencies: tuple[str, ...] = (),
) -> RequirementCandidate:
    return RequirementCandidate(
        statement=quote,
        quote=quote,
        source=RequirementSource.RULE,
        external_ref=reference,
        kind=kind,
        priority=priority,
        confidence=0.9,
        dependencies=dependencies,
        locator=LOCATOR,
    )


def model(
    quote: str = REFUND,
    *,
    reference: str | None = None,
    kind: RequirementKind = RequirementKind.UNKNOWN,
    priority: RequirementPriority = RequirementPriority.UNKNOWN,
    statement: str | None = None,
) -> RequirementCandidate:
    return RequirementCandidate(
        statement=statement or quote,
        quote=quote,
        source=RequirementSource.MODEL,
        external_ref=reference,
        kind=kind,
        priority=priority,
        locator=None,
    )


class TestIdentity:
    def test_the_same_quote_is_one_requirement(self) -> None:
        merged = merge_candidates([rule()], [model()])

        assert len(merged) == 1
        assert merged[0].source is RequirementSource.BOTH

    def test_a_longer_model_quote_still_matches(self) -> None:
        merged = merge_candidates([rule()], [model("3. Refunds " + REFUND)])

        assert len(merged) == 1

    def test_differing_whitespace_still_matches(self) -> None:
        merged = merge_candidates([rule()], [model(REFUND.replace(" ", "\n  "))])

        assert len(merged) == 1

    def test_a_requirement_only_the_model_found_is_kept(self) -> None:
        merged = merge_candidates([rule()], [model(NOVEL)])

        assert len(merged) == 2
        assert merged[1].source is RequirementSource.MODEL

    def test_rule_findings_keep_document_order(self) -> None:
        merged = merge_candidates([rule(), rule(CHECKOUT, reference="NFR-004")], [model(NOVEL)])

        assert [item.external_ref for item in merged] == ["REQ-010", "NFR-004", None]


class TestTheIdentifierGuard:
    def test_an_identifier_absent_from_the_quote_is_dropped(self) -> None:
        """The most convincing fabrication available: a plausible reference."""
        merged = merge_candidates(
            [rule(NOVEL, reference=None)], [model(NOVEL, reference="REQ-017")]
        )

        assert merged[0].external_ref is None

    def test_an_identifier_present_in_the_quote_is_kept(self) -> None:
        quote = "REQ-021 The platform shall retain dispute evidence for seven years."
        merged = merge_candidates(
            [rule(quote, reference=None)], [model(quote, reference="REQ-021")]
        )

        assert merged[0].external_ref == "REQ-021"

    def test_a_normalised_identifier_is_recognised(self) -> None:
        """Documents write REQ-010; a model may normalise it to REQ-10."""
        merged = merge_candidates(
            [rule(REFUND, reference=None)], [model(REFUND, reference="REQ-10")]
        )

        assert merged[0].external_ref == "REQ-10"

    def test_a_shorter_number_does_not_vouch_for_a_longer_one(self) -> None:
        """Numeric comparison, not substring. REQ-1 is not REQ-17."""
        quote = "REQ-017 The platform shall retain dispute evidence for seven years."
        merged = merge_candidates([rule(quote, reference=None)], [model(quote, reference="REQ-1")])

        assert merged[0].external_ref is None

    def test_the_rules_identifier_is_never_displaced(self) -> None:
        merged = merge_candidates([rule()], [model(REFUND, reference="REQ-999")])

        assert merged[0].external_ref == "REQ-010"


class TestClassificationConflicts:
    def test_a_stated_kind_beats_unknown(self) -> None:
        merged = merge_candidates(
            [rule(NOVEL, reference=None, kind=RequirementKind.UNKNOWN)],
            [model(NOVEL, kind=RequirementKind.NON_FUNCTIONAL)],
        )

        assert merged[0].kind is RequirementKind.NON_FUNCTIONAL

    def test_the_documents_own_prefix_outranks_the_model(self) -> None:
        """``NFR-004`` is the author classifying it. No model outranks that."""
        merged = merge_candidates(
            [rule(CHECKOUT, reference="NFR-004", kind=RequirementKind.NON_FUNCTIONAL)],
            [model(CHECKOUT, kind=RequirementKind.FUNCTIONAL)],
        )

        assert merged[0].kind is RequirementKind.NON_FUNCTIONAL

    def test_the_model_wins_where_the_rule_only_guessed(self) -> None:
        """A bare REQ- prefix says nothing about kind; the agent read the prose."""
        merged = merge_candidates(
            [rule(kind=RequirementKind.FUNCTIONAL)],
            [model(kind=RequirementKind.BUSINESS_RULE)],
        )

        assert merged[0].kind is RequirementKind.BUSINESS_RULE

    def test_the_higher_confidence_is_kept(self) -> None:
        merged = merge_candidates([rule()], [model()])

        assert merged[0].confidence == 0.9


class TestProvenanceSurvives:
    def test_the_rules_locator_is_preserved(self) -> None:
        """A model has no offsets; losing the rule's would lose grounding."""
        merged = merge_candidates([rule()], [model()])

        assert merged[0].locator == LOCATOR

    def test_a_model_only_requirement_has_no_locator(self) -> None:
        merged = merge_candidates([], [model(NOVEL)])

        assert merged[0].locator is None


class TestAnalysis:
    def test_a_verdict_is_applied_to_its_requirement(self) -> None:
        analysis = RequirementAnalysis(
            items=[
                AnalysedRequirement(
                    quote=REFUND,
                    statement="Refunds are accepted for thirty calendar days.",
                    kind=RequirementKind.BUSINESS_RULE,
                    priority=RequirementPriority.MUST,
                    acceptance_criteria=["A refund on day 30 succeeds."],
                )
            ]
        )

        updated = apply_analysis([rule(kind=RequirementKind.UNKNOWN)], analysis)

        assert updated[0].kind is RequirementKind.BUSINESS_RULE
        assert updated[0].acceptance_criteria == ("A refund on day 30 succeeds.",)

    def test_analysis_marks_the_requirement_as_seen_by_both(self) -> None:
        updated = apply_analysis(
            [rule()],
            RequirementAnalysis(items=[AnalysedRequirement(quote=REFUND, statement=REFUND)]),
        )

        assert updated[0].source is RequirementSource.BOTH

    def test_a_verdict_about_nothing_is_discarded(self) -> None:
        """The agent was classifying, not searching. An item matching no
        input is a mismatch or an invention; either way it is not a
        requirement."""
        analysis = RequirementAnalysis(items=[AnalysedRequirement(quote=NOVEL, statement=NOVEL)])

        updated = apply_analysis([rule()], analysis)

        assert len(updated) == 1
        assert updated[0].quote == REFUND

    def test_a_discarded_verdict_is_reportable(self) -> None:
        analysis = RequirementAnalysis(items=[AnalysedRequirement(quote=NOVEL, statement=NOVEL)])

        orphans = unmatched_analysis([rule()], analysis)

        assert len(orphans) == 1

    def test_dependencies_not_in_the_quote_are_dropped(self) -> None:
        analysis = RequirementAnalysis(
            items=[
                AnalysedRequirement(
                    quote=REFUND, statement=REFUND, dependencies=["REQ-004", "REQ-010"]
                )
            ]
        )

        updated = apply_analysis([rule()], analysis)

        # REQ-010 is in the quote; REQ-004 is not.
        assert "REQ-004" not in updated[0].dependencies

    def test_an_edit_never_replaces_the_quote(self) -> None:
        """The quote is what grounding verified. Analysis may restate, not resource."""
        analysis = RequirementAnalysis(
            items=[AnalysedRequirement(quote=REFUND, statement="A tidier sentence entirely.")]
        )

        updated = apply_analysis([rule()], analysis)

        assert updated[0].quote == REFUND
        assert updated[0].statement == "A tidier sentence entirely."


class TestEmptyInputs:
    def test_no_model_output_leaves_the_rules_untouched(self) -> None:
        merged = merge_candidates([rule()], [])

        assert len(merged) == 1
        assert merged[0].source is RequirementSource.RULE

    def test_no_rule_output_keeps_the_model_findings(self) -> None:
        merged = merge_candidates([], [model(NOVEL)])

        assert len(merged) == 1

    def test_nothing_in_nothing_out(self) -> None:
        assert merge_candidates([], []) == []
