"""Document text extraction.

Pure functions over bytes: no database, no network, no LLM. That is what
lets the extractors be tested against real fixture files with no fixtures
beyond the files themselves.
"""

from __future__ import annotations

from app.rag.extraction.base import (
    EncryptedDocumentError,
    ExtractedDocument,
    ExtractedPage,
    ExtractionError,
    TextExtractor,
)
from app.rag.extraction.docx_ import DocxExtractor
from app.rag.extraction.pdf import PdfExtractor
from app.rag.extraction.plain import PlainTextExtractor
from app.utils.file_types import FileFormat

_EXTRACTORS: dict[FileFormat, TextExtractor] = {
    FileFormat.PDF: PdfExtractor(),
    FileFormat.DOCX: DocxExtractor(),
    FileFormat.MARKDOWN: PlainTextExtractor(),
    FileFormat.PLAIN_TEXT: PlainTextExtractor(),
}


def extractor_for(file_format: FileFormat) -> TextExtractor:
    try:
        return _EXTRACTORS[file_format]
    except KeyError as exc:  # pragma: no cover - guarded by upload validation
        raise ExtractionError(f"No extractor for {file_format}.") from exc


def extract(data: bytes, file_format: FileFormat) -> ExtractedDocument:
    return extractor_for(file_format).extract(data)


__all__ = [
    "DocxExtractor",
    "EncryptedDocumentError",
    "ExtractedDocument",
    "ExtractedPage",
    "ExtractionError",
    "PdfExtractor",
    "PlainTextExtractor",
    "TextExtractor",
    "extract",
    "extractor_for",
]
