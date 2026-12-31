"""Format sniffing: what the bytes say, not what the name claims."""

from __future__ import annotations

import pytest

from app.utils.file_types import (
    SNIFF_LENGTH,
    FileFormat,
    format_for_extension,
    is_consistent,
    sniff_format,
)


class TestSniffFormat:
    def test_recognises_a_pdf(self) -> None:
        assert sniff_format(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3") is FileFormat.PDF

    def test_recognises_a_zip_container_as_docx(self) -> None:
        assert sniff_format(b"PK\x03\x04\x14\x00\x06\x00") is FileFormat.DOCX

    @pytest.mark.parametrize("magic", [b"PK\x05\x06", b"PK\x07\x08"])
    def test_recognises_the_odd_zip_headers(self, magic: bytes) -> None:
        """An empty or spanned archive is still a ZIP, and should say so."""
        assert sniff_format(magic + b"\x00" * 8) is FileFormat.DOCX

    def test_recognises_plain_text(self) -> None:
        assert sniff_format(b"# Requirements\n\nThe system shall...") is FileFormat.PLAIN_TEXT

    def test_tolerates_a_utf8_bom(self) -> None:
        assert sniff_format(b"\xef\xbb\xbfHello") is FileFormat.PLAIN_TEXT

    def test_rejects_binary_content(self) -> None:
        """A NUL byte is the cheap, reliable binary signal."""
        assert sniff_format(b"MZ\x90\x00\x03\x00\x00\x00") is None

    def test_rejects_an_empty_head(self) -> None:
        assert sniff_format(b"") is None

    def test_a_truncated_multibyte_character_is_still_text(self) -> None:
        """The sniff window can cut a character in half.

        That is an artefact of reading only the first bytes, not evidence
        that the file is binary — a UTF-8 document whose 512th byte lands
        mid-character must not be rejected.
        """
        # Byte 511 onwards is an em-dash, so the window keeps only two of
        # its three bytes.
        text = ("a" * (SNIFF_LENGTH - 2) + "— and more").encode("utf-8")
        head = text[:SNIFF_LENGTH]
        with pytest.raises(UnicodeDecodeError):
            head.decode("utf-8")  # the window really does split a character
        assert sniff_format(head) is FileFormat.PLAIN_TEXT

    def test_rejects_genuinely_broken_utf8_early_in_the_stream(self) -> None:
        """A bad byte near the start is not a truncation artefact."""
        assert sniff_format(b"\xff\xfe\xfd" + b"a" * 100) is None


class TestExtensionMapping:
    @pytest.mark.parametrize(
        ("extension", "expected"),
        [
            (".pdf", FileFormat.PDF),
            (".PDF", FileFormat.PDF),
            (".docx", FileFormat.DOCX),
            (".md", FileFormat.MARKDOWN),
            (".markdown", FileFormat.MARKDOWN),
            (".txt", FileFormat.PLAIN_TEXT),
        ],
    )
    def test_known_extensions(self, extension: str, expected: FileFormat) -> None:
        assert format_for_extension(extension) is expected

    @pytest.mark.parametrize("extension", [".exe", ".doc", ".pdf.exe", ".zip", ""])
    def test_everything_else_is_unknown(self, extension: str) -> None:
        """An allow-list means a format nobody considered is refused."""
        assert format_for_extension(extension) is None


class TestConsistency:
    def test_markdown_and_text_are_interchangeable(self) -> None:
        """They share a signature; the extension picks between them."""
        assert is_consistent(FileFormat.MARKDOWN, FileFormat.PLAIN_TEXT)
        assert is_consistent(FileFormat.PLAIN_TEXT, FileFormat.PLAIN_TEXT)

    def test_a_pdf_extension_over_zip_bytes_is_rejected(self) -> None:
        assert not is_consistent(FileFormat.PDF, FileFormat.DOCX)

    def test_a_docx_extension_over_text_bytes_is_rejected(self) -> None:
        assert not is_consistent(FileFormat.DOCX, FileFormat.PLAIN_TEXT)

    def test_matching_formats_agree(self) -> None:
        assert is_consistent(FileFormat.PDF, FileFormat.PDF)
