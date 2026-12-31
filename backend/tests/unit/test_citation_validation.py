"""Checking a citation against the passage it points at.

The thing these tests defend is the *asymmetry*. A missing "unsupported" is
a quality shortfall; a wrong one is an accusation against a correct answer,
and a reader who sees one false alarm stops believing the rest. So the
validator is required to reach for ``UNCHECKED`` whenever it is unsure, and
most of what follows pins the cases where it must **not** cry wolf.
"""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.models.enums import CitationSupport
from app.rag.validation.overlap import OverlapValidator, claims_by_ordinal
from app.schemas.generation import Passage

SETTINGS = Settings(_env_file=None)

REFUND = (
    "REQ-010 The refund window shall be thirty calendar days from the date of "
    "delivery. A refund requested after the refund window has closed shall be "
    "rejected with an explanatory message."
)
SECURITY = (
    "REQ-021 All data in transit shall use TLS 1.3 or later. Connections "
    "offering only an earlier protocol version shall be refused."
)


def passage(ordinal: int, text: str) -> Passage:
    return Passage(
        ordinal=ordinal,
        text=text,
        document_filename="srs.pdf",
        page_start=1,
        page_end=1,
        pagination_fidelity="exact",
    )


def validator(**overrides: object) -> OverlapValidator:
    return OverlapValidator(settings=Settings(_env_file=None, **overrides))  # type: ignore[arg-type]


class TestSupported:
    async def test_a_claim_drawn_from_its_passage_is_supported(self) -> None:
        verdicts = await validator().validate(
            answer="The refund window is thirty calendar days from delivery. [1]",
            passages=[passage(1, REFUND)],
            cited_ordinals=(1,),
        )

        assert verdicts[1].support is CitationSupport.SUPPORTED
        assert verdicts[1].detail is None

    async def test_a_paraphrase_that_keeps_the_terms_is_supported(self) -> None:
        verdicts = await validator().validate(
            answer="Refunds must be requested within the thirty calendar day window. [1]",
            passages=[passage(1, REFUND)],
            cited_ordinals=(1,),
        )

        assert verdicts[1].support is CitationSupport.SUPPORTED

    async def test_each_citation_is_judged_against_its_own_passage(self) -> None:
        answer = (
            "The refund window is thirty calendar days. [1] "
            "Data in transit must use TLS 1.3 or later. [2]"
        )
        verdicts = await validator().validate(
            answer=answer,
            passages=[passage(1, REFUND), passage(2, SECURITY)],
            cited_ordinals=(1, 2),
        )

        assert verdicts[1].support is CitationSupport.SUPPORTED
        assert verdicts[2].support is CitationSupport.SUPPORTED


class TestUnsupported:
    async def test_a_figure_the_passage_does_not_contain_is_caught(self) -> None:
        """The sharpest signal available without a model. Both sentences
        share every content term; the number is the entire answer."""
        verdicts = await validator().validate(
            answer="The refund window is 14 calendar days from delivery. [1]",
            passages=[passage(1, REFUND)],
            cited_ordinals=(1,),
        )

        assert verdicts[1].support is CitationSupport.UNSUPPORTED
        assert "14" in (verdicts[1].detail or "")

    async def test_a_claim_citing_an_unrelated_passage_is_caught(self) -> None:
        verdicts = await validator().validate(
            answer="Merchants may export their account data within a day. [1]",
            passages=[passage(1, SECURITY)],
            cited_ordinals=(1,),
        )

        assert verdicts[1].support is CitationSupport.UNSUPPORTED

    async def test_a_number_the_passage_does_contain_is_not_flagged(self) -> None:
        """TLS *1.3* appears verbatim. Flagging it would be the false alarm
        this whole design is arranged to avoid."""
        verdicts = await validator().validate(
            answer="Connections must use TLS 1.3 or later. [1]",
            passages=[passage(1, SECURITY)],
            cited_ordinals=(1,),
        )

        assert verdicts[1].support is CitationSupport.SUPPORTED


class TestAbstaining:
    async def test_an_uncited_answer_is_not_judged_at_all(self) -> None:
        """When the model cites nothing, every retrieved passage is recorded
        so the reader can check the answer -- explicitly not a claim that
        any of them supports it. Judging them would invent an assertion
        nobody made, and flag every one of them."""
        verdicts = await validator().validate(
            answer="An answer with no markers at all.",
            passages=[passage(1, REFUND), passage(2, SECURITY)],
            cited_ordinals=(),
        )

        assert verdicts == {}

    async def test_a_partial_match_abstains_rather_than_accuses(self) -> None:
        """Enough shared wording to be plausibly about the same thing, not
        enough to assert it. That band is exactly where a cheap check should
        say "I do not know" instead of picking a side."""
        verdicts = await validator().validate(
            answer="The refund window closes once merchants complete onboarding paperwork. [1]",
            passages=[passage(1, REFUND)],
            cited_ordinals=(1,),
        )

        assert verdicts[1].support is CitationSupport.UNCHECKED
        assert verdicts[1].detail

    async def test_a_citation_with_no_sentence_attached_is_unchecked(self) -> None:
        verdicts = await validator().validate(
            answer="The refund window is thirty calendar days. [1]",
            passages=[passage(1, REFUND), passage(2, SECURITY)],
            cited_ordinals=(1, 2),
        )

        assert verdicts[2].support is CitationSupport.UNCHECKED

    async def test_a_sentence_with_nothing_to_compare_is_unchecked(self) -> None:
        verdicts = await validator().validate(
            answer="It is. [1]",
            passages=[passage(1, REFUND)],
            cited_ordinals=(1,),
        )

        assert verdicts[1].support is CitationSupport.UNCHECKED

    async def test_a_missing_passage_never_becomes_an_accusation(self) -> None:
        verdicts = await validator().validate(
            answer="The refund window is thirty calendar days. [9]",
            passages=[passage(1, REFUND)],
            cited_ordinals=(9,),
        )

        assert verdicts[9].support is CitationSupport.UNCHECKED

    async def test_every_cited_ordinal_gets_a_verdict(self) -> None:
        """The service writes one citation row per ordinal and reads a
        verdict for each. A missing key would be a KeyError on the answer
        path, which a quality check must never cause."""
        verdicts = await validator().validate(
            answer="Something vague. [1] [2] [3]",
            passages=[passage(1, REFUND), passage(2, SECURITY)],
            cited_ordinals=(1, 2, 3),
        )

        assert set(verdicts) == {1, 2, 3}


class TestClaimSplitting:
    def test_a_marker_binds_to_its_own_sentence(self) -> None:
        claims = claims_by_ordinal("The window is thirty days. [1] TLS 1.3 is required. [2]")

        assert "thirty" in claims[1][0]
        assert "TLS" in claims[2][0]

    def test_a_sentence_citing_two_passages_is_judged_against_both(self) -> None:
        claims = claims_by_ordinal("Refunds and security are covered. [1][2]")

        assert claims[1] == claims[2]

    def test_an_answer_with_no_markers_yields_nothing(self) -> None:
        assert claims_by_ordinal("No citations here at all.") == {}


class TestThreshold:
    @pytest.mark.parametrize("overlap", [0.1, 0.5, 0.9])
    async def test_a_verbatim_claim_is_supported_at_any_threshold(self, overlap: float) -> None:
        verdicts = await validator(citation_support_min_overlap=overlap).validate(
            answer="The refund window shall be thirty calendar days from the date of delivery. [1]",
            passages=[passage(1, REFUND)],
            cited_ordinals=(1,),
        )

        assert verdicts[1].support is CitationSupport.SUPPORTED

    async def test_the_threshold_is_read_from_settings(self) -> None:
        assert validator(citation_support_min_overlap=0.9).min_overlap == 0.9
        assert validator().min_overlap == SETTINGS.citation_support_min_overlap


class TestAwkwardAnswers:
    def test_a_marker_before_any_sentence_attaches_to_nothing(self) -> None:
        """A model that opens with "[1] The window is…" has cited before
        claiming anything. There is no sentence to judge yet, and inventing
        one from the text that follows would judge a claim against a
        citation the model had not yet made."""
        assert claims_by_ordinal("[1] The window is thirty days.") == {}

    async def test_an_answer_that_opens_with_a_marker_is_unchecked(self) -> None:
        verdicts = await validator().validate(
            answer="[1] The refund window is thirty calendar days.",
            passages=[passage(1, REFUND)],
            cited_ordinals=(1,),
        )

        assert verdicts[1].support is CitationSupport.UNCHECKED

    async def test_several_missing_figures_are_all_named(self) -> None:
        """One warning listing both beats two warnings, and a reader
        checking the passage needs to know which numbers to look for."""
        verdicts = await validator().validate(
            answer="The window is 14 days and the limit is 999 pounds. [1]",
            passages=[passage(1, REFUND)],
            cited_ordinals=(1,),
        )

        detail = verdicts[1].detail or ""
        assert "14" in detail
        assert "999" in detail
        assert " or " in detail
