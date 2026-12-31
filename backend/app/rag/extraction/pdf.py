"""PDF extraction via PyMuPDF.

PDF is the only format in scope that genuinely stores pages, so this is the
one extractor that can report ``EXACT`` pagination. Every page the document
declares produces a page here — including blank ones — because dropping an
empty page would silently renumber everything after it, and a citation to
"page 7" would then point at page 8 in the reader's viewer.
"""

from __future__ import annotations

import pymupdf

from app.core.logging import get_logger
from app.models.enums import PaginationFidelity
from app.rag.extraction.base import (
    EncryptedDocumentError,
    ExtractedDocument,
    ExtractedPage,
    ExtractionError,
)

logger = get_logger(__name__)

#: Metadata keys worth keeping. The rest is producer noise.
INTERESTING_METADATA = ("title", "author", "subject", "creationDate")


class PdfExtractor:
    def extract(self, data: bytes) -> ExtractedDocument:
        try:
            document = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:  # pymupdf raises a variety of types
            raise ExtractionError(f"The PDF could not be opened: {exc}") from exc

        try:
            if document.needs_pass:
                raise EncryptedDocumentError(
                    "This PDF is password-protected. Remove the password and upload it again."
                )

            # Indexed rather than iterated: PyMuPDF's Document is iterable
            # at runtime but not typed as such, and load_page makes the
            # 0-based-index/1-based-page-number conversion explicit.
            pages = [
                # Blank pages are kept on purpose: see the module docstring.
                ExtractedPage(
                    page_number=index + 1,
                    text=document.load_page(index).get_text("text") or "",
                )
                for index in range(document.page_count)
            ]
            metadata = {
                key: str(value)
                for key, value in (document.metadata or {}).items()
                if key in INTERESTING_METADATA and value
            }
        finally:
            document.close()

        extracted = ExtractedDocument(
            pages=pages,
            pagination=PaginationFidelity.EXACT,
            metadata=metadata,
        )
        if not extracted.has_text and extracted.page_count:
            # Valid file, no text layer — almost always a scan. Said plainly
            # rather than reported as success with empty content.
            logger.info("pdf_has_no_text_layer", pages=extracted.page_count)
        return extracted
