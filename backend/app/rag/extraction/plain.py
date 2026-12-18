"""Plain-text and Markdown extraction.

There is no pagination to report and none is invented: the whole file is
page 1 and the fidelity is ``NONE``, so a citation renderer knows to show a
character offset or a heading rather than a page number that would be
meaningless.
"""

from __future__ import annotations

from app.models.enums import PaginationFidelity
from app.rag.extraction.base import (
    ExtractedDocument,
    ExtractedPage,
    ExtractionError,
)

UTF8_BOM = b"\xef\xbb\xbf"
UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")

#: Last-resort encoding. cp1252 maps every byte, so it can never fail —
#: which is exactly why it must be tried last and never as a guess.
FALLBACK_ENCODING = "cp1252"


class PlainTextExtractor:
    def extract(self, data: bytes) -> ExtractedDocument:
        text = decode_text(data)
        return ExtractedDocument(
            pages=[ExtractedPage(page_number=1, text=text)],
            pagination=PaginationFidelity.NONE,
        )


def decode_text(data: bytes) -> str:
    """Decode bytes to text, preferring correctness over succeeding.

    The order matters, and it is **not** "try each encoding until one
    works". ``utf-16`` accepts almost any even-length byte string and turns
    cp1252 text into plausible-looking CJK; a naive try-in-turn loop
    therefore corrupts Windows-authored files roughly half the time,
    depending only on whether their length happens to be even.

    So UTF-16 is used only when the file announces itself with a BOM, which
    is the only honest evidence that it is UTF-16.
    """
    if data.startswith(UTF16_BOMS):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise ExtractionError(
                "The file begins with a UTF-16 byte-order mark but is not valid UTF-16."
            ) from exc

    if data.startswith(UTF8_BOM):
        data = data.removeprefix(UTF8_BOM)

    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        # Not UTF-8. Almost always Windows-authored text with smart quotes.
        return data.decode(FALLBACK_ENCODING)
