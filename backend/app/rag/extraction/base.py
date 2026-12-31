"""Extraction result types.

The unit of extraction is a **page**, not a blob of text, because every
citation produced from Phase 4 onwards points at one. A page therefore
carries its own number *and* a statement of how much that number can be
trusted — see :class:`~app.models.enums.PaginationFidelity`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from app.models.enums import PaginationFidelity


class ExtractionError(RuntimeError):
    """The file could not be read as the format it claimed to be."""


class EncryptedDocumentError(ExtractionError):
    """The file is password-protected.

    Separated from a general failure because it is the one extraction
    failure a user can actually do something about.
    """


@dataclass(frozen=True, slots=True)
class ExtractedPage:
    #: 1-based, matching what a reader sees in a viewer. Never 0-based.
    page_number: int
    text: str

    @property
    def is_empty(self) -> bool:
        return not self.text.strip()


@dataclass(frozen=True, slots=True)
class ExtractedDocument:
    pages: list[ExtractedPage] = field(default_factory=list)
    pagination: PaginationFidelity = PaginationFidelity.NONE
    #: Format-reported metadata (title, author). Treated as untrusted data:
    #: it is content an uploader controls, never configuration.
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def text(self) -> str:
        """All pages joined. For search and display, never for citation."""
        return "\n\n".join(page.text for page in self.pages)

    @property
    def character_count(self) -> int:
        return sum(len(page.text) for page in self.pages)

    @property
    def has_text(self) -> bool:
        """False for a scanned PDF with no text layer.

        Worth distinguishing from a failed extraction: the file is valid and
        was read correctly, it simply contains images of words. OCR is not in
        scope, so the honest answer is to mark it and say so.
        """
        return any(not page.is_empty for page in self.pages)


class TextExtractor(Protocol):
    """Turns document bytes into pages of plain text."""

    def extract(self, data: bytes) -> ExtractedDocument: ...
