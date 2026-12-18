"""Upload policy: filenames, allow-lists and content/extension agreement."""

from __future__ import annotations

import pytest

from app.services.upload_validation import (
    MAX_FILENAME_LENGTH,
    UploadRejected,
    ValidatedUpload,
    sanitise_filename,
    validate_upload,
)
from app.utils.file_types import FileFormat

PDF_BYTES = b"%PDF-1.7\n1 0 obj\n"
DOCX_BYTES = b"PK\x03\x04\x14\x00\x06\x00[Content_Types].xml"
TEXT_BYTES = b"The system shall produce an audit trail.\n"


class TestSanitiseFilename:
    @pytest.mark.parametrize(
        "raw",
        [
            "../../../etc/passwd.txt",
            "..\\..\\windows\\system32\\config.txt",
            "/absolute/path/report.txt",
            "C:\\Users\\victim\\report.txt",
        ],
    )
    def test_path_components_are_stripped(self, raw: str) -> None:
        """Both path flavours reduce, because a client can send either.

        This is defence in depth, not the defence: the stored key is
        generated and never contains this name at all.
        """
        result = sanitise_filename(raw)
        assert "/" not in result
        assert "\\" not in result
        assert ".." not in result

    def test_control_characters_are_replaced(self) -> None:
        assert "\n" not in sanitise_filename("evil\nname.txt")
        assert "\x00" not in sanitise_filename("evil\x00name.txt")

    @pytest.mark.parametrize("raw", ["CON.txt", "nul.pdf", "LPT1.docx", "AUX"])
    def test_windows_reserved_names_are_prefixed(self, raw: str) -> None:
        """``CON.txt`` cannot be written on Windows, so move it aside."""
        assert sanitise_filename(raw).startswith("file-")

    def test_an_ordinary_reserved_looking_name_is_left_alone(self) -> None:
        assert sanitise_filename("console-spec.md") == "console-spec.md"

    @pytest.mark.parametrize("raw", [None, "", "   ", "...", "///"])
    def test_empty_names_fall_back(self, raw: str | None) -> None:
        assert sanitise_filename(raw) == "document"

    def test_long_names_are_truncated_but_keep_their_extension(self) -> None:
        """Truncating the extension away would lose the format evidence."""
        result = sanitise_filename("a" * 400 + ".pdf")
        assert len(result) <= MAX_FILENAME_LENGTH
        assert result.endswith(".pdf")

    def test_unicode_is_normalised(self) -> None:
        assert sanitise_filename("\ufb01le.pdf") == "file.pdf"

    def test_a_normal_name_survives(self) -> None:
        assert sanitise_filename("Payments SRS v2.pdf") == "Payments SRS v2.pdf"

    def test_underscores_are_left_alone(self) -> None:
        """A download should carry the name the user uploaded.

        Underscores are safe in a filename. Rewriting them to spaces would
        hand back `three pages.pdf` for a `three_pages.pdf` upload, which is
        a surprise with nothing bought for it.
        """
        assert sanitise_filename("three_pages.pdf") == "three_pages.pdf"

    def test_runs_of_whitespace_still_collapse(self) -> None:
        assert sanitise_filename("Payments   SRS.pdf") == "Payments SRS.pdf"


class TestValidateUpload:
    def test_accepts_a_pdf(self) -> None:
        result = validate_upload(filename="spec.pdf", head=PDF_BYTES)
        assert isinstance(result, ValidatedUpload)
        assert result.file_format is FileFormat.PDF
        assert result.content_type == "application/pdf"

    def test_accepts_a_docx(self) -> None:
        result = validate_upload(filename="brd.docx", head=DOCX_BYTES)
        assert isinstance(result, ValidatedUpload)
        assert result.file_format is FileFormat.DOCX

    def test_markdown_is_distinguished_from_text_by_extension(self) -> None:
        """They share a signature, so the allow-listed extension decides."""
        md = validate_upload(filename="notes.md", head=TEXT_BYTES)
        txt = validate_upload(filename="notes.txt", head=TEXT_BYTES)
        assert isinstance(md, ValidatedUpload) and md.file_format is FileFormat.MARKDOWN
        assert isinstance(txt, ValidatedUpload) and txt.file_format is FileFormat.PLAIN_TEXT

    def test_the_declared_content_type_is_never_trusted(self) -> None:
        """There is no parameter for it. The bytes are the only evidence."""
        result = validate_upload(filename="spec.pdf", head=PDF_BYTES)
        assert isinstance(result, ValidatedUpload)
        assert result.content_type == "application/pdf"

    @pytest.mark.parametrize(
        ("filename", "head", "reason"),
        [
            ("payload", PDF_BYTES, "missing_extension"),
            ("payload.exe", b"MZ\x90\x00", "unsupported_type"),
            ("archive.zip", DOCX_BYTES, "unsupported_type"),
            ("spec.pdf", b"", "empty_file"),
            # Unrecognisable bytes are reported as such whatever the
            # extension says: there is no second format to mismatch with.
            ("spec.pdf", b"\x00\x01\x02\x03binary", "unrecognised_content"),
            ("notes.txt", b"\x00\x01\x02\x03binary", "unrecognised_content"),
        ],
    )
    def test_rejections(self, filename: str, head: bytes, reason: str) -> None:
        result = validate_upload(filename=filename, head=head)
        assert isinstance(result, UploadRejected)
        assert result.reason == reason

    def test_a_zip_renamed_to_pdf_is_caught(self) -> None:
        """The case the whole magic-byte check exists for."""
        result = validate_upload(filename="invoice.pdf", head=DOCX_BYTES)
        assert isinstance(result, UploadRejected)
        assert result.reason == "content_mismatch"

    def test_a_pdf_renamed_to_docx_is_caught(self) -> None:
        result = validate_upload(filename="invoice.docx", head=PDF_BYTES)
        assert isinstance(result, UploadRejected)
        assert result.reason == "content_mismatch"

    def test_a_double_extension_is_judged_on_the_last_one(self) -> None:
        result = validate_upload(filename="report.pdf.exe", head=PDF_BYTES)
        assert isinstance(result, UploadRejected)
        assert result.reason == "unsupported_type"

    def test_a_traversing_name_is_accepted_but_neutralised(self) -> None:
        """Rejecting it would be theatre: the name is never a path here."""
        result = validate_upload(filename="../../etc/spec.pdf", head=PDF_BYTES)
        assert isinstance(result, ValidatedUpload)
        assert result.filename == "spec.pdf"

    def test_rejection_detail_never_echoes_file_content(self) -> None:
        """Error text is read by humans and logged; content is confidential."""
        secret = b"\x00SALARY: 250000 CONFIDENTIAL"
        result = validate_upload(filename="payroll.txt", head=secret)
        assert isinstance(result, UploadRejected)
        assert "SALARY" not in result.detail
