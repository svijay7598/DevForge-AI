"""Page-aware chunking.

Chunking is usually described as "split text into overlapping windows", and
that part is easy. The part that matters here is what happens to the page
numbers while you do it, because a chunk that has lost track of its page
cannot be cited, and a chunk that has guessed its page cites the wrong one.

The approach: concatenate the pages once, remembering the character span
each page occupies, then map every window back onto those spans. A window
that crosses a page boundary reports both ends — ``pages 4-5`` — rather than
rounding to whichever page contributed more text.

Splitting prefers paragraph breaks, then line breaks, then sentence ends,
then word boundaries, and only cuts mid-word when a single run of text is
longer than a whole chunk. Preferring real boundaries is not cosmetic: a
chunk that begins halfway through a sentence embeds badly and reads worse
when a user opens the citation.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models.enums import PaginationFidelity
from app.rag.chunking.base import Chunk, ChunkingConfig
from app.rag.extraction.base import ExtractedPage

#: Inserted between pages so a chunk spanning a boundary does not glue the
#: last word of one page to the first word of the next.
PAGE_SEPARATOR = "\n\n"

#: Break points in order of preference. The splitter looks backwards from the
#: window edge for the first of these it can find.
BREAK_CANDIDATES = ("\n\n", "\n", ". ", ".\n", "? ", "! ", "; ", " ")

#: How far back from the window edge a break may be taken, as a fraction of
#: the chunk size. Searching the whole chunk would let a paragraph break near
#: the start produce a 90%-empty chunk.
MAX_BREAK_LOOKBACK = 0.35


@dataclass(frozen=True, slots=True)
class _PageSpan:
    start: int
    end: int
    page_number: int


class PageAwareChunker:
    def __init__(self, config: ChunkingConfig | None = None) -> None:
        self.config = config or ChunkingConfig()

    def split(
        self,
        pages: list[ExtractedPage],
        pagination: PaginationFidelity,
    ) -> list[Chunk]:
        text, spans = self._flatten(pages)
        if not text.strip() or not spans:
            return []

        chunks: list[Chunk] = []
        for index, (start, end) in enumerate(self._windows(text)):
            body = text[start:end]
            stripped = body.strip()
            if len(stripped) < self.config.min_chars:
                continue

            # Map the *stripped* span, so leading separator whitespace from a
            # previous page cannot drag the citation back a page.
            lead = len(body) - len(body.lstrip())
            trail = len(body) - len(body.rstrip())
            page_start, page_end = self._pages_for(spans, start + lead, end - trail)

            chunks.append(
                Chunk(
                    index=len(chunks),
                    text=stripped,
                    page_start=page_start,
                    page_end=page_end,
                    pagination=pagination,
                )
            )
            del index

        if not chunks:
            # The whole document is shorter than min_chars. That guard exists
            # to drop fragments left over from splitting, not to make a short
            # document permanently unsearchable — so emit it whole.
            stripped = text.strip()
            lead = len(text) - len(text.lstrip())
            page_start, page_end = self._pages_for(spans, lead, lead + len(stripped))
            chunks.append(
                Chunk(
                    index=0,
                    text=stripped,
                    page_start=page_start,
                    page_end=page_end,
                    pagination=pagination,
                )
            )
        return chunks

    # ------------------------------------------------------------------ parts
    def _flatten(self, pages: list[ExtractedPage]) -> tuple[str, list[_PageSpan]]:
        """Join the pages, remembering where each one landed.

        Blank pages contribute no text but are not an error: Phase 3 keeps
        them so numbering does not shift, and a chunk simply never starts on
        one.
        """
        parts: list[str] = []
        spans: list[_PageSpan] = []
        offset = 0
        for page in pages:
            if not page.text.strip():
                continue
            start = offset
            parts.append(page.text)
            offset += len(page.text)
            spans.append(_PageSpan(start=start, end=offset, page_number=page.page_number))
            parts.append(PAGE_SEPARATOR)
            offset += len(PAGE_SEPARATOR)
        return "".join(parts), spans

    def _windows(self, text: str) -> list[tuple[int, int]]:
        size = self.config.size_chars
        overlap = self.config.overlap_chars
        length = len(text)
        windows: list[tuple[int, int]] = []

        position = 0
        while position < length:
            edge = min(position + size, length)
            # A tail shorter than one chunk's minimum would either be dropped
            # (losing text) or emitted as a fragment. Absorb it instead.
            if length - edge < self.config.min_chars:
                edge = length
            else:
                edge = self._break_before(text, position, edge)

            windows.append((position, edge))
            if edge >= length:
                break
            # max(..., position + 1) is a deadlock guard: if a break lands
            # back at the window start, the loop must still advance.
            position = self._align_start(text, max(position + 1, edge - overlap))

        return windows

    @staticmethod
    def _align_start(text: str, position: int) -> int:
        """Nudge an overlap window forward off the middle of a word.

        Character overlap lands wherever arithmetic puts it, which is often
        inside a word — a chunk beginning 'ha. Requirement' embeds a broken
        token and reads like a transcription error when a user opens the
        citation. Giving up a few characters of overlap is the cheaper side
        of that trade.
        """
        length = len(text)
        if position <= 0 or position >= length:
            return position
        if text[position - 1].isspace() or text[position].isspace():
            return position
        nudged = position
        # Bounded: a single unbroken run longer than this is not prose, and
        # the window should start where it was told rather than skip it.
        limit = min(length, position + 40)
        while nudged < limit and not text[nudged].isspace():
            nudged += 1
        while nudged < length and text[nudged].isspace():
            nudged += 1
        return nudged if nudged < length else position

    def _break_before(self, text: str, start: int, edge: int) -> int:
        """Find a natural break at or before ``edge``."""
        floor = max(start + 1, edge - int(self.config.size_chars * MAX_BREAK_LOOKBACK))
        for candidate in BREAK_CANDIDATES:
            found = text.rfind(candidate, floor, edge)
            if found != -1:
                return found + len(candidate)
        return edge

    @staticmethod
    def _pages_for(spans: list[_PageSpan], start: int, end: int) -> tuple[int, int]:
        """Which pages does ``[start, end)`` touch?

        Falls back to the nearest span rather than raising: a chunk that is
        entirely separator whitespace has no page of its own, and reporting
        the neighbouring page is better than failing the whole document.
        """
        touched = [s.page_number for s in spans if s.start < end and s.end > start]
        if touched:
            return touched[0], touched[-1]
        nearest = min(spans, key=lambda s: abs(s.start - start))
        return nearest.page_number, nearest.page_number


def chunk_pages(
    pages: list[ExtractedPage],
    pagination: PaginationFidelity,
    config: ChunkingConfig | None = None,
) -> list[Chunk]:
    return PageAwareChunker(config).split(pages, pagination)
