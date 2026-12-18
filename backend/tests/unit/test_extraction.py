"""Extraction, against real files.

These run on generated-but-genuine PDFs and DOCXs rather than mocks,
because the thing under test is how third-party parsers behave on real
bytes. A mocked PyMuPDF would prove nothing about page numbering, and page
numbering is what every later citation rests on.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.models.enums import PaginationFidelity
from app.rag.extraction import (
    EncryptedDocumentError,
    ExtractionError,
    extract,
    extractor_for,
)
from app.rag.extraction.plain import decode_text
from app.utils.file_types import FileFormat

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "documents"


def read(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class TestPdfExtraction:
    def test_page_numbers_match_the_pages(self) -> None:
        """The property every downstream citation depends on.

        Each fixture page carries its own marker, so an off-by-one or a
        reordering shows up as a mismatch rather than as plausible text.
        """
        document = extract(read("three_pages.pdf"), FileFormat.PDF)
        assert document.page_count == 3
        for page in document.pages:
            assert f"PAGE {page.page_number} MARKER" in page.text

    def test_pages_are_one_based(self) -> None:
        document = extract(read("three_pages.pdf"), FileFormat.PDF)
        assert [p.page_number for p in document.pages] == [1, 2, 3]

    def test_pdf_pagination_is_exact(self) -> None:
        document = extract(read("three_pages.pdf"), FileFormat.PDF)
        assert document.pagination is PaginationFidelity.EXACT

    def test_a_blank_page_is_kept_so_numbering_does_not_shift(self) -> None:
        """Dropping an empty page would renumber every page after it.

        Page 3 would then be served as page 2, and a citation pointing at it
        would send the reader to the wrong place — silently.
        """
        document = extract(read("blank_middle_page.pdf"), FileFormat.PDF)
        assert document.page_count == 3
        assert document.pages[1].is_empty
        assert "THIRD" in document.pages[2].text
        assert document.pages[2].page_number == 3

    def test_an_encrypted_pdf_is_refused_distinctly(self) -> None:
        """Separated from a generic failure: the user can fix this one."""
        with pytest.raises(EncryptedDocumentError):
            extract(read("encrypted.pdf"), FileFormat.PDF)

    def test_a_non_pdf_raises_extraction_error(self) -> None:
        with pytest.raises(ExtractionError):
            extract(b"this is not a pdf at all", FileFormat.PDF)

    def test_metadata_is_collected_but_stays_data(self) -> None:
        document = extract(read("three_pages.pdf"), FileFormat.PDF)
        assert all(isinstance(v, str) for v in document.metadata.values())


class TestDocxExtraction:
    def test_pagination_is_approximate_not_exact(self) -> None:
        """DOCX has no pages until something lays it out.

        Reporting EXACT here would be a lie that a citation would inherit.
        See docs/adr/0009.
        """
        document = extract(read("three_blocks.docx"), FileFormat.DOCX)
        assert document.pagination is PaginationFidelity.APPROXIMATE

    def test_explicit_page_breaks_split_blocks(self) -> None:
        document = extract(read("three_blocks.docx"), FileFormat.DOCX)
        assert document.page_count == 3

    def test_a_document_with_no_breaks_is_a_single_block(self) -> None:
        document = extract(read("no_breaks.docx"), FileFormat.DOCX)
        assert document.page_count == 1
        assert document.pagination is PaginationFidelity.APPROXIMATE

    def test_table_cells_are_captured_in_reading_order(self) -> None:
        """Tables carry requirement IDs; losing them loses requirements."""
        document = extract(read("three_blocks.docx"), FileFormat.DOCX)
        assert "REQ-001" in document.text

    def test_a_non_docx_raises_extraction_error(self) -> None:
        with pytest.raises(ExtractionError):
            extract(b"%PDF-1.7 definitely not a docx", FileFormat.DOCX)


class TestPlainTextExtraction:
    def test_text_is_one_block_with_no_pagination_claim(self) -> None:
        """A .txt has no pages at all, so it claims none."""
        document = extract(read("sample.txt"), FileFormat.PLAIN_TEXT)
        assert document.page_count == 1
        assert document.pagination is PaginationFidelity.NONE

    def test_markdown_is_handled_by_the_same_extractor(self) -> None:
        assert type(extractor_for(FileFormat.MARKDOWN)) is type(
            extractor_for(FileFormat.PLAIN_TEXT)
        )
        document = extract(read("sample.md"), FileFormat.MARKDOWN)
        assert document.has_text


class TestDecodeText:
    def test_utf8(self) -> None:
        assert decode_text("caf\u00e9".encode()) == "caf\u00e9"

    def test_utf8_bom_is_stripped(self) -> None:
        assert decode_text(b"\xef\xbb\xbfhello") == "hello"

    @pytest.mark.parametrize("bom", [b"\xff\xfe", b"\xfe\xff"])
    def test_utf16_only_when_a_bom_says_so(self, bom: bytes) -> None:
        text = "requirement"
        encoding = "utf-16-le" if bom == b"\xff\xfe" else "utf-16-be"
        assert decode_text(bom + text.encode(encoding)) == text

    def test_cp1252_smart_quotes_decode_to_the_right_code_points(self) -> None:
        """The regression that an encoding-guessing loop got wrong.

        A try-UTF-16-next loop will happily decode even-length cp1252 bytes
        into CJK mojibake, because UTF-16 without a BOM can "succeed" on
        almost anything. UTF-16 is therefore only ever chosen by BOM.
        """
        decoded = decode_text(read("windows_1252.txt"))
        assert "\u201c" in decoded and "\u201d" in decoded
        assert "\u2014" in decoded

    @pytest.mark.parametrize("payload", [b"\x93quoted\x94", b"\x93quoted\x94!"])
    def test_cp1252_decodes_at_both_parities(self, payload: bytes) -> None:
        """Even- and odd-length inputs must take the same path.

        The original bug only hid because the fixture happened to be odd.
        """
        decoded = decode_text(payload)
        assert decoded.startswith("\u201c")


class TestExtractorSelection:
    def test_every_accepted_format_has_an_extractor(self) -> None:
        for file_format in FileFormat:
            assert extractor_for(file_format) is not None
