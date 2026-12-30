"""Grounding: the check that decides whether a requirement is real.

The tests that matter here are the negative ones. It is easy to write a
matcher that finds a quote; the question is whether it refuses a quote that
is *nearly* right, because a matcher that accepts a paraphrase accepts a
fabrication wearing a paraphrase's clothes.

So: a sentence with one word changed must not ground. A plausible sentence
about the same subject must not ground. A quote short enough to appear
everywhere must not ground. Those three are the guard; the rest is
bookkeeping.
"""

from __future__ import annotations

import uuid

import pytest

from app.agents.requirements.schemas import MIN_QUOTE_CHARS as SCHEMA_MIN_QUOTE_CHARS
from app.schemas.extraction import SourceLocator, SourcePage
from app.services.grounding import MIN_QUOTE_CHARS, PageIndex
from app.utils.text import normalise_for_match, normalise_with_offsets

DOCUMENT_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")
OTHER_DOCUMENT = uuid.UUID("33333333-3333-4333-8333-333333333333")

REFUNDS = (
    "3. Refunds\n"
    "REQ-010 The refund window shall be thirty calendar days from the date of delivery.\n"
    "REQ-013 The platform shall notify the merchant within one business day."
)
CHECKOUT = "NFR-004 The checkout service shall respond within 400 ms at the 95th percentile."


def page(text: str, *, number: int = 3, document_id: uuid.UUID = DOCUMENT_ID) -> SourcePage:
    return SourcePage(
        document_id=document_id,
        document_filename="srs_payments.pdf",
        pagination_fidelity="exact",
        page_number=number,
        text=text,
    )


@pytest.fixture
def index() -> PageIndex:
    return PageIndex([page(REFUNDS, number=3), page(CHECKOUT, number=4)])


class TestWhatGrounds:
    def test_an_exact_quote_grounds(self, index: PageIndex) -> None:
        span = index.ground("The refund window shall be thirty calendar days")

        assert span is not None
        assert span.page_number == 3
        assert span.document_id == DOCUMENT_ID

    def test_the_offsets_slice_the_quote_back_out(self, index: PageIndex) -> None:
        """A span that cannot be sliced back is a span nobody can check."""
        span = index.ground("The refund window shall be thirty calendar days")

        assert span is not None
        assert REFUNDS[span.char_start : span.char_end] == span.quote

    def test_collapsed_whitespace_still_grounds(self, index: PageIndex) -> None:
        """PDF text layers break lines mid-sentence; a true quote survives it."""
        span = index.ground("REQ-013 The platform shall   notify\n  the merchant")

        assert span is not None
        assert span.page_number == 3

    def test_a_quote_grounds_regardless_of_case(self, index: PageIndex) -> None:
        span = index.ground("THE REFUND WINDOW SHALL BE THIRTY CALENDAR DAYS")

        assert span is not None

    def test_the_stored_quote_is_the_documents_words(self, index: PageIndex) -> None:
        """Not the extractor's rendering of them.

        A reviewer comparing the requirement against the page must see the
        page's own text, including the formatting a tidier normalised away.
        """
        span = index.ground("THE REFUND WINDOW SHALL BE THIRTY CALENDAR DAYS")

        assert span is not None
        assert span.quote == "The refund window shall be thirty calendar days"

    def test_a_later_page_is_searched_too(self, index: PageIndex) -> None:
        span = index.ground("The checkout service shall respond within 400 ms")

        assert span is not None
        assert span.page_number == 4


class TestWhatDoesNotGround:
    def test_a_paraphrase_does_not_ground(self, index: PageIndex) -> None:
        """The guard. This sentence is true, well-formed, and not in the document."""
        span = index.ground("Refunds must be requested within thirty days of delivery")

        assert span is None

    def test_one_changed_word_does_not_ground(self, index: PageIndex) -> None:
        """Sixty is not thirty, and the difference is the whole requirement."""
        span = index.ground("The refund window shall be sixty calendar days from the date")

        assert span is None

    def test_an_invented_requirement_does_not_ground(self, index: PageIndex) -> None:
        span = index.ground(
            "REQ-017 The platform shall offer partial refunds at the merchant's discretion."
        )

        assert span is None

    def test_a_quote_shorter_than_the_floor_is_refused(self, index: PageIndex) -> None:
        """ "shall notify" appears on nearly every page and proves nothing."""
        short = "shall notify"
        assert len(short) < MIN_QUOTE_CHARS

        assert index.ground(short) is None

    def test_text_assembled_from_two_pages_does_not_ground(self, index: PageIndex) -> None:
        span = index.ground("within one business day. NFR-004 The checkout service shall")

        assert span is None

    def test_an_empty_quote_is_refused(self, index: PageIndex) -> None:
        assert index.ground("") is None
        assert index.ground("     ") is None


class TestLocators:
    def test_a_correct_locator_is_used(self, index: PageIndex) -> None:
        quote = "The refund window shall be thirty calendar days"
        start = REFUNDS.index(quote)
        locator = SourceLocator(
            document_id=DOCUMENT_ID,
            page_number=3,
            char_start=start,
            char_end=start + len(quote),
        )

        span = index.ground(quote, locator)

        assert span is not None
        assert span.char_start == start

    def test_a_wrong_locator_falls_back_to_searching(self, index: PageIndex) -> None:
        """A hint, never an assertion.

        A confidently wrong locator must cost a little time, not produce a
        false citation and not lose a true requirement.
        """
        quote = "The refund window shall be thirty calendar days"
        wrong = SourceLocator(
            document_id=DOCUMENT_ID, page_number=3, char_start=0, char_end=len(quote)
        )

        span = index.ground(quote, wrong)

        assert span is not None
        assert REFUNDS[span.char_start : span.char_end] == quote

    def test_a_locator_naming_an_unknown_document_is_ignored(self, index: PageIndex) -> None:
        quote = "The refund window shall be thirty calendar days"
        foreign = SourceLocator(
            document_id=OTHER_DOCUMENT, page_number=3, char_start=0, char_end=10
        )

        span = index.ground(quote, foreign)

        assert span is not None
        assert span.document_id == DOCUMENT_ID

    def test_an_out_of_range_locator_is_ignored(self, index: PageIndex) -> None:
        quote = "The refund window shall be thirty calendar days"
        absurd = SourceLocator(
            document_id=DOCUMENT_ID, page_number=3, char_start=0, char_end=10_000
        )

        assert index.ground(quote, absurd) is not None

    def test_a_locator_cannot_ground_a_quote_that_is_not_there(self) -> None:
        """The one that would matter if locators were trusted.

        An extractor offering offsets *and* a quote that does not live at
        them must not get a citation out of the offsets alone.
        """
        index = PageIndex([page(REFUNDS)])
        locator = SourceLocator(document_id=DOCUMENT_ID, page_number=3, char_start=0, char_end=60)

        assert index.ground("The platform shall issue partial refunds on request", locator) is None


class TestNormalisation:
    def test_both_normalisers_agree(self) -> None:
        """Two definitions that drift apart would be a punctuation bug
        presenting as a merge bug."""
        for sample in (REFUNDS, CHECKOUT, "  Mixed   CASE\n\ttext  ", ""):
            assert normalise_for_match(sample) == normalise_with_offsets(sample)[0]

    def test_offsets_are_within_the_source(self) -> None:
        normalised, offsets = normalise_with_offsets(REFUNDS)

        assert len(normalised) == len(offsets)
        assert all(0 <= offset < len(REFUNDS) for offset in offsets)

    def test_punctuation_is_preserved(self) -> None:
        """Stripping it would let "thirty days" match "thirty, days"."""
        assert "," in normalise_for_match("thirty, days")

    def test_the_schema_floor_matches_the_grounding_floor(self) -> None:
        """A schema that accepts shorter quotes than grounding can use would
        turn a type error into a silent unresolved entry."""
        assert SCHEMA_MIN_QUOTE_CHARS == MIN_QUOTE_CHARS


class TestEmptyCorpus:
    def test_nothing_grounds_against_no_pages(self) -> None:
        index = PageIndex([])

        assert len(index) == 0
        assert index.ground("The refund window shall be thirty calendar days") is None
