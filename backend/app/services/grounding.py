"""Checking that a proposed requirement came from somewhere real.

One rule, applied to every candidate before it can become a row:

    The quote must actually appear in one of the pages that were read.

If it does, the requirement is stored with the document, page and character
offsets where it was found — which is the traceability Phase 6 promises and
the anti-fabrication guard, obtained from the same operation. If it does
not, the candidate is recorded as *unresolved* with that reason, and a
reviewer sees that something was proposed and could not be sourced.

**What this deliberately does not do is fuzzy matching.** A grounding check
that accepts an approximate match is a grounding check that can be argued
into accepting an invention, and it would make ``ungrounded_count`` read
zero while meaning nothing. Exactly two relaxations are allowed, both of
which preserve the property that the model did not supply any *words* of its
own:

* whitespace runs collapse to a single space — PDF text layers break lines
  mid-sentence, and insisting on byte equality would reject true quotes;
* comparison is case-insensitive — extractors routinely normalise an
  ALL-CAPS heading.

Anything beyond that is a paraphrase, and a paraphrase is exactly what this
module exists to refuse.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.schemas.extraction import SourceLocator, SourcePage
from app.utils.text import normalise_with_offsets

#: Shortest quote that can ground a requirement. Without a floor, a model
#: could "support" any statement with the word "shall", which appears on
#: nearly every page of a specification and therefore proves nothing. Twenty
#: characters is roughly a clause.
MIN_QUOTE_CHARS = 20

#: Reasons, phrased for a person reading the review screen rather than for a
#: log. These are the only ways grounding fails, and each tells the reviewer
#: something different about what to do next.
REASON_TOO_SHORT = (
    "The supporting quote was too short to identify a specific passage, so this "
    "could not be tied to the documents."
)
REASON_NOT_FOUND = (
    "The supporting quote does not appear in any page of this project's documents. "
    "It was not stored as a requirement because nothing in the source says it."
)


@dataclass(frozen=True, slots=True)
class GroundedSpan:
    """Where a quote was actually found.

    ``quote`` is the text **as it appears in the document**, not as the
    extractor wrote it. That matters: the row records what the source says,
    so a reviewer comparing the requirement against the page sees the page's
    own words, including any formatting the extractor normalised away.
    """

    document_id: uuid.UUID
    document_filename: str
    pagination_fidelity: str
    page_number: int
    char_start: int
    char_end: int
    quote: str


class PageIndex:
    """Normalised pages, prepared once and searched many times.

    An extraction run grounds every candidate against every page, so the
    normalisation is done up front rather than per candidate — a run over a
    300-page specification would otherwise re-walk the whole corpus for each
    proposal.
    """

    def __init__(self, pages: list[SourcePage]) -> None:
        self._pages = pages
        self._index = [normalise_with_offsets(page.text) for page in pages]
        self._by_document: dict[tuple[uuid.UUID, int], int] = {
            (page.document_id, page.page_number): position for position, page in enumerate(pages)
        }

    def __len__(self) -> int:
        return len(self._pages)

    def ground(self, quote: str, locator: SourceLocator | None = None) -> GroundedSpan | None:
        """Find a quote, preferring the locator the extractor offered.

        A locator is a hint, never an assertion. When it is right this is a
        single comparison; when it is wrong — or absent, which is the normal
        case for a model — the search runs anyway. A confidently wrong
        locator therefore costs a little time, not a false citation.
        """
        wanted, _ = normalise_with_offsets(quote)
        if len(wanted) < MIN_QUOTE_CHARS:
            return None

        if locator is not None:
            span = self._at(locator, wanted)
            if span is not None:
                return span

        for position in range(len(self._pages)):
            span = self._search(position, wanted)
            if span is not None:
                return span
        return None

    # ----------------------------------------------------------- internals

    def _at(self, locator: SourceLocator, wanted: str) -> GroundedSpan | None:
        """Verify an offered locator, without trusting any part of it."""
        position = self._by_document.get((locator.document_id, locator.page_number))
        if position is None:
            return None
        page = self._pages[position]
        if not 0 <= locator.char_start < locator.char_end <= len(page.text):
            return None
        claimed, _ = normalise_with_offsets(page.text[locator.char_start : locator.char_end])
        if claimed != wanted:
            return None
        return _span(page, locator.char_start, locator.char_end)

    def _search(self, position: int, wanted: str) -> GroundedSpan | None:
        normalised, offsets = self._index[position]
        found = normalised.find(wanted)
        if found < 0:
            return None
        page = self._pages[position]
        start = offsets[found]
        end = offsets[found + len(wanted) - 1] + 1
        return _span(page, start, end)


def _span(page: SourcePage, start: int, end: int) -> GroundedSpan:
    return GroundedSpan(
        document_id=page.document_id,
        document_filename=page.document_filename,
        pagination_fidelity=page.pagination_fidelity,
        page_number=page.page_number,
        char_start=start,
        char_end=end,
        # The document's own words, not the extractor's rendering of them.
        quote=page.text[start:end],
    )
