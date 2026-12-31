"""Orchestration: rules, then agents, then the merge — and what happens when
a step fails.

The agent path cannot be reached with the default provider: the extractor
deliberately checks whether a real model is configured and runs rules alone
when it is not, because running two agents against the mock would produce a
rules-shaped result labelled as having been read by a model. So these tests
inject agents directly and declare a model available, which exercises the
orchestration without a credential anywhere.

What is being pinned is mostly failure behaviour. A run reads every page of
every document before an agent is called; "the provider timed out, here are
the forty requirements the rules found" and "the run is lost" differ only in
this module.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.agents.base import AgentOutcome
from app.agents.requirements.analysis_agent import MAX_BATCH_ITEMS, batch_candidates
from app.agents.requirements.brd_agent import batch_pages
from app.agents.requirements.extractor import AgentRequirementExtractor
from app.agents.requirements.schemas import (
    AnalysedRequirement,
    BrdExtraction,
    ExtractedRequirement,
    RequirementAnalysis,
    UnresolvedNote,
)
from app.models.enums import RequirementKind, RequirementSource
from app.schemas.extraction import SourcePage

DOCUMENT_ID = uuid.UUID("55555555-5555-4555-8555-555555555555")

LABELLED = "REQ-010 The refund window shall be thirty calendar days from the date of delivery."
UNLABELLED = "The platform shall retain dispute evidence for seven years after closure."


def page(text: str = LABELLED, *, number: int = 1) -> SourcePage:
    return SourcePage(
        document_id=DOCUMENT_ID,
        document_filename="srs.pdf",
        pagination_fidelity="exact",
        page_number=number,
        text=text,
    )


class FakeAgent:
    """Returns prepared outcomes, one per call, and records its inputs."""

    prompt_version = "fake.v1"

    def __init__(self, *outcomes: AgentOutcome[Any]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    async def run(self, **kwargs: Any) -> AgentOutcome[Any]:
        self.calls.append(kwargs)
        if not self._outcomes:
            raise AssertionError("the agent was called more times than it was prepared for")
        return self._outcomes.pop(0)


def succeeded(result: Any) -> AgentOutcome[Any]:
    return AgentOutcome(
        result=result,
        prompt_version="fake.v1",
        actual_model="groq:fictional-8b",
        is_mock=False,
    )


def failed(message: str = "The model provider failed.") -> AgentOutcome[Any]:
    return AgentOutcome(error=message, prompt_version="fake.v1", actual_model="groq:fictional-8b")


def extractor(
    brd: FakeAgent | None = None,
    analysis: FakeAgent | None = None,
    *,
    model: bool = True,
    monkeypatch: pytest.MonkeyPatch | None = None,
) -> AgentRequirementExtractor:
    built = AgentRequirementExtractor(
        brd_agent=brd or FakeAgent(succeeded(BrdExtraction())),  # type: ignore[arg-type]
        analysis_agent=analysis or FakeAgent(succeeded(RequirementAnalysis())),  # type: ignore[arg-type]
    )
    if monkeypatch is not None:
        monkeypatch.setattr(built, "_model_available", lambda _preferences: model)
    return built


class TestTheCredentialFreePath:
    async def test_no_model_means_rules_alone(self) -> None:
        """A supported configuration, not a degraded one."""
        outcome = await AgentRequirementExtractor().extract(pages=[page()])

        assert outcome.used_rules is True
        assert outcome.used_model is False
        assert outcome.candidates

    async def test_no_model_means_no_agent_is_called(self) -> None:
        brd = FakeAgent()  # prepared for zero calls; any call raises

        built = AgentRequirementExtractor(brd_agent=brd)  # type: ignore[arg-type]
        await built.extract(pages=[page()])

        assert brd.calls == []

    async def test_the_run_claims_no_model_output(self) -> None:
        outcome = await AgentRequirementExtractor().extract(pages=[page()])

        assert outcome.model_id is None
        assert outcome.prompt_versions == {}


class TestTheModelPath:
    async def test_an_agent_finding_is_merged_with_the_rules(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        brd = FakeAgent(
            succeeded(
                BrdExtraction(
                    requirements=[ExtractedRequirement(statement=UNLABELLED, quote=UNLABELLED)]
                )
            )
        )

        outcome = await extractor(brd, monkeypatch=monkeypatch).extract(
            pages=[page(f"{LABELLED}\n{UNLABELLED}")]
        )

        statements = [item.statement for item in outcome.candidates]
        assert any(UNLABELLED in item for item in statements)

    async def test_both_engines_finding_one_requirement_is_recorded_as_both(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        brd = FakeAgent(
            succeeded(
                BrdExtraction(
                    requirements=[ExtractedRequirement(statement=LABELLED, quote=LABELLED)]
                )
            )
        )

        outcome = await extractor(brd, monkeypatch=monkeypatch).extract(pages=[page()])

        assert outcome.candidates[0].source is RequirementSource.BOTH

    async def test_the_classifier_sees_the_merged_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        analysis = FakeAgent(succeeded(RequirementAnalysis()))

        await extractor(analysis=analysis, monkeypatch=monkeypatch).extract(pages=[page()])

        assert analysis.calls
        assert analysis.calls[0]["candidates"]

    async def test_a_classification_is_applied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        analysis = FakeAgent(
            succeeded(
                RequirementAnalysis(
                    items=[
                        AnalysedRequirement(
                            quote=LABELLED,
                            statement=LABELLED,
                            kind=RequirementKind.BUSINESS_RULE,
                            acceptance_criteria=["A refund on day 31 is rejected."],
                        )
                    ]
                )
            )
        )

        outcome = await extractor(analysis=analysis, monkeypatch=monkeypatch).extract(
            pages=[page()]
        )

        assert outcome.candidates[0].kind is RequirementKind.BUSINESS_RULE
        assert outcome.candidates[0].acceptance_criteria == ("A refund on day 31 is rejected.",)

    async def test_what_answered_is_recorded(self, monkeypatch: pytest.MonkeyPatch) -> None:
        outcome = await extractor(monkeypatch=monkeypatch).extract(pages=[page()])

        assert outcome.used_model is True
        assert outcome.model_id == "groq:fictional-8b"
        assert outcome.prompt_versions["brd_extraction"] == "fake.v1"

    async def test_the_business_context_is_collected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        brd = FakeAgent(
            succeeded(
                BrdExtraction(
                    objectives=["Reduce refund disputes."],
                    stakeholders=["Merchant support"],
                )
            )
        )

        outcome = await extractor(brd, monkeypatch=monkeypatch).extract(pages=[page()])

        assert outcome.brd_profile["objectives"] == ["Reduce refund disputes."]
        assert outcome.brd_profile["stakeholders"] == ["Merchant support"]

    async def test_an_agents_unresolved_note_is_carried_through(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        brd = FakeAgent(
            succeeded(
                BrdExtraction(
                    unresolved=[
                        UnresolvedNote(
                            note="Two sections give different refund windows.",
                            reason="They contradict each other.",
                        )
                    ]
                )
            )
        )

        outcome = await extractor(brd, monkeypatch=monkeypatch).extract(pages=[page()])

        assert any("contradict" in item.reason for item in outcome.unresolved)


class TestFailuresAreReturned:
    async def test_an_agent_failure_keeps_the_rule_findings(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The whole reason failures are returned rather than raised."""
        outcome = await extractor(FakeAgent(failed()), monkeypatch=monkeypatch).extract(
            pages=[page()]
        )

        assert outcome.candidates
        assert outcome.error is not None
        assert outcome.partial is True

    async def test_a_reading_failure_names_the_step(self, monkeypatch: pytest.MonkeyPatch) -> None:
        outcome = await extractor(FakeAgent(failed()), monkeypatch=monkeypatch).extract(
            pages=[page()]
        )

        assert "document-reading agent" in (outcome.error or "")

    async def test_a_classification_failure_names_its_own_step(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        outcome = await extractor(analysis=FakeAgent(failed()), monkeypatch=monkeypatch).extract(
            pages=[page()]
        )

        assert "classification agent" in (outcome.error or "")

    async def test_both_failures_are_reported_not_just_the_first(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A reviewer should see everything that went wrong, once."""
        outcome = await extractor(
            FakeAgent(failed()), FakeAgent(failed()), monkeypatch=monkeypatch
        ).extract(pages=[page()])

        assert "document-reading agent" in (outcome.error or "")
        assert "classification agent" in (outcome.error or "")

    async def test_a_partial_reading_failure_says_how_much_was_missed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Short coverage read as a short specification is the real danger."""
        pages = [page(LABELLED * 400, number=1), page(UNLABELLED, number=2)]
        assert len(batch_pages(pages)) > 1

        brd = FakeAgent(succeeded(BrdExtraction()), failed())
        outcome = await extractor(brd, monkeypatch=monkeypatch).extract(pages=pages)

        assert "may be missing" in (outcome.error or "")

    async def test_no_candidates_means_the_classifier_is_not_called(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        analysis = FakeAgent()  # any call raises

        outcome = await extractor(analysis=analysis, monkeypatch=monkeypatch).extract(
            pages=[page("A meeting was held on Tuesday to discuss the quarter.")]
        )

        assert outcome.candidates == ()
        assert analysis.calls == []


class TestBatching:
    def test_pages_are_never_split_across_calls(self) -> None:
        """Half a quote grounds against nothing."""
        pages = [page(LABELLED * 400, number=1), page(LABELLED * 400, number=2)]

        batches = batch_pages(pages)

        assert sum(len(batch) for batch in batches) == len(pages)
        assert all(batch for batch in batches)

    def test_a_single_oversized_page_still_goes_alone(self) -> None:
        batches = batch_pages([page(LABELLED * 4000)])

        assert len(batches) == 1
        assert len(batches[0]) == 1

    def test_candidates_are_batched_in_order(self) -> None:
        from app.schemas.extraction import RequirementCandidate

        candidates = [
            RequirementCandidate(statement=f"R{index}", quote=f"Q{index}")
            for index in range(MAX_BATCH_ITEMS * 2 + 3)
        ]

        batches = batch_candidates(candidates)

        assert [item for batch in batches for item in batch] == candidates
        assert all(len(batch) <= MAX_BATCH_ITEMS for batch in batches)

    def test_no_pages_means_no_batches(self) -> None:
        assert batch_pages([]) == []
        assert batch_candidates([]) == []
