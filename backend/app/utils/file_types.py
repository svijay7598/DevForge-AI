"""File-type detection by content, not by what the uploader claimed.

A browser-supplied ``Content-Type`` and a file extension are both just
strings the client chose. Neither is evidence. This module looks at the
leading bytes, which is the only part of an upload the uploader cannot
rename.

Deliberately implemented in pure Python rather than with ``python-magic``:
that package needs the ``libmagic`` native library, which is a per-platform
install step that would break a fresh Windows clone, and we need to
recognise exactly four formats. A general-purpose identifier would be more
surface for less benefit.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

#: Enough bytes to see every signature below, including the ZIP local-file
#: header that identifies a DOCX.
SNIFF_LENGTH = 512


class FileFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    MARKDOWN = "markdown"
    PLAIN_TEXT = "text"


@dataclass(frozen=True, slots=True)
class FormatInfo:
    format: FileFormat
    #: What we will store and serve, regardless of what the client sent.
    content_type: str
    extensions: frozenset[str]


FORMATS: dict[FileFormat, FormatInfo] = {
    FileFormat.PDF: FormatInfo(FileFormat.PDF, "application/pdf", frozenset({".pdf"})),
    FileFormat.DOCX: FormatInfo(
        FileFormat.DOCX,
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        frozenset({".docx"}),
    ),
    FileFormat.MARKDOWN: FormatInfo(
        FileFormat.MARKDOWN, "text/markdown", frozenset({".md", ".markdown"})
    ),
    FileFormat.PLAIN_TEXT: FormatInfo(
        FileFormat.PLAIN_TEXT, "text/plain", frozenset({".txt", ".text"})
    ),
}

EXTENSION_TO_FORMAT: dict[str, FileFormat] = {
    extension: info.format for info in FORMATS.values() for extension in info.extensions
}

PDF_MAGIC = b"%PDF-"
ZIP_MAGIC = b"PK\x03\x04"
#: An empty or spanned ZIP. A DOCX is never either of these, but reporting
#: them as "not a zip at all" would be misleading in a log.
ZIP_EMPTY_MAGICS = (b"PK\x05\x06", b"PK\x07\x08")
UTF8_BOM = b"\xef\xbb\xbf"


def sniff_format(head: bytes) -> FileFormat | None:
    """Identify the format from the leading bytes, or ``None`` if unknown.

    Markdown and plain text are indistinguishable by signature — both are
    just text — so this returns ``PLAIN_TEXT`` for any decodable text and
    leaves the markdown-versus-text distinction to the extension. That is
    safe: the two are handled identically by the extractor, and neither can
    smuggle the other.
    """
    if head.startswith(PDF_MAGIC):
        return FileFormat.PDF
    if head.startswith(ZIP_MAGIC) or head.startswith(ZIP_EMPTY_MAGICS):
        # A DOCX is a ZIP. Confirming it is specifically a Word document
        # means opening the archive, which the extractor does; at this layer
        # "it really is a ZIP" is the claim being checked.
        return FileFormat.DOCX
    if _looks_like_text(head):
        return FileFormat.PLAIN_TEXT
    return None


def _looks_like_text(head: bytes) -> bool:
    """True when the bytes decode as UTF-8 and carry no NUL.

    A NUL byte is the cheap, reliable signal that something is binary; no
    legitimate UTF-8 text document contains one.
    """
    if not head:
        # An empty file is not text; it is nothing. The size check rejects it
        # with a clearer message than a decode error would.
        return False
    candidate = head.removeprefix(UTF8_BOM)
    if b"\x00" in candidate:
        return False
    try:
        # A sniff window can cut a multi-byte character in half, so a
        # trailing-truncation error is not evidence of binary content.
        candidate.decode("utf-8")
    except UnicodeDecodeError as exc:
        return exc.end >= len(candidate) - 3 and exc.start > 0
    return True


def format_for_extension(extension: str) -> FileFormat | None:
    return EXTENSION_TO_FORMAT.get(extension.lower())


def is_consistent(declared: FileFormat, sniffed: FileFormat) -> bool:
    """Do the extension and the content agree?

    Markdown and plain text share a signature, so either extension is
    consistent with sniffed text. Everything else must match exactly — a
    ``.pdf`` whose bytes are a ZIP is rejected.
    """
    text_formats = {FileFormat.MARKDOWN, FileFormat.PLAIN_TEXT}
    if declared in text_formats and sniffed in text_formats:
        return True
    return declared == sniffed
