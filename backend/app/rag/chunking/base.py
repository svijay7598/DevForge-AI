"""Chunk types.

A chunk is the unit that gets embedded, retrieved and cited. It therefore
has to carry enough provenance to answer "where did this come from?" without
a second query — which page, and how much that page number can be trusted.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models.enums import PaginationFidelity


@dataclass(frozen=True, slots=True)
class ChunkingConfig:
    size_chars: int = 1200
    overlap_chars: int = 150
    min_chars: int = 80

    def __post_init__(self) -> None:
        if self.overlap_chars >= self.size_chars:
            # Otherwise each window starts at or before the previous one and
            # the splitter loops forever.
            raise ValueError("overlap_chars must be smaller than size_chars")
        if self.size_chars <= 0:
            raise ValueError("size_chars must be positive")


@dataclass(frozen=True, slots=True)
class Chunk:
    """One retrievable span of a document."""

    #: Position in the document, 0-based. Stable for a given extraction, so
    #: a re-embed without a re-extract keeps the same identities.
    index: int
    text: str
    #: Page the chunk *starts* on, 1-based.
    page_start: int
    #: Page it ends on. Equal to ``page_start`` unless the chunk spans a page
    #: boundary, which is why a citation says "pages 4–5" rather than
    #: silently picking one.
    page_end: int
    #: Copied from the document, not recomputed. A citation that renders
    #: "page 4" has to know whether that is a real page or an approximation.
    pagination: PaginationFidelity

    @property
    def character_count(self) -> int:
        return len(self.text)

    @property
    def spans_pages(self) -> bool:
        return self.page_end != self.page_start
