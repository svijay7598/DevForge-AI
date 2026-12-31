"""What DevForge accepts as an upload, and why.

The policy, in one place so it can be reviewed as one thing:

1. The **extension** must be on the allow-list. Rejecting by allow-list
   rather than blocking a deny-list of dangerous extensions means a format
   nobody considered is refused by default.
2. The **leading bytes** must agree with the extension. A client-declared
   ``Content-Type`` is never consulted for this: it is a string the client
   chose and carries no evidence.
3. The **size** is capped, and the cap is enforced while streaming, not
   after the body is in memory (see ``app/storage/local.py``).
4. The stored filename is **generated**, never the user's. The user's name
   is sanitised and kept for display only.

Returns a :class:`ValidatedUpload` rather than raising for every failure
mode, so the caller can decide what to do with the diagnosis — the API turns
it into an RFC 7807 problem, and the tests assert on the reason code.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath

from app.utils.file_types import (
    FORMATS,
    SNIFF_LENGTH,
    FileFormat,
    format_for_extension,
    is_consistent,
    sniff_format,
)

#: Longest filename we keep for display. Postgres would take more; 255 is
#: the limit a filesystem download would survive.
MAX_FILENAME_LENGTH = 255

#: Characters that are illegal in a Windows filename, plus control
#: characters, plus the ones that make a Content-Disposition header
#: ambiguous. Replaced rather than stripped so "a/b.pdf" cannot silently
#: become "ab.pdf" and collide with a different upload.
_UNSAFE_CHARACTERS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
#: Runs of whitespace collapse to one space. Underscores are deliberately
#: left alone: they are perfectly safe in a filename, and rewriting them
#: would hand the user back a download named differently from what they
#: uploaded for no security benefit at all.
_COLLAPSE_WHITESPACE = re.compile(r"\s+")

#: Reserved device names on Windows. A file literally called ``CON.txt``
#: cannot be written there, so it is prefixed rather than rejected.
_WINDOWS_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

FALLBACK_FILENAME = "document"


@dataclass(frozen=True, slots=True)
class ValidatedUpload:
    filename: str
    file_format: FileFormat
    content_type: str


@dataclass(frozen=True, slots=True)
class UploadRejected:
    """Why an upload was refused, in words a user can act on."""

    reason: str
    detail: str


def sanitise_filename(raw: str | None) -> str:
    """Make a client-supplied filename safe to store and display.

    This name never determines where bytes are written — the storage layer
    generates its own key — so this is about display, download headers and
    log hygiene rather than path traversal. Path traversal is handled by not
    using the name at all.
    """
    if not raw:
        return FALLBACK_FILENAME

    # A browser may send a full path (some older ones do, and a scripted
    # client can send anything). Take the last component under *both* path
    # flavours, so "..\\..\\evil.pdf" and "../../evil.pdf" both reduce.
    name = PureWindowsPath(PurePosixPath(raw).name).name

    # Normalise first: "ﬁle.pdf" with a ligature and "file.pdf" should not
    # be two different display names.
    name = unicodedata.normalize("NFKC", name)
    name = _UNSAFE_CHARACTERS.sub("-", name)
    name = _COLLAPSE_WHITESPACE.sub(" ", name).strip(" .-")

    if not name:
        return FALLBACK_FILENAME

    stem, dot, suffix = name.rpartition(".")
    # Windows refuses CON, NUL, LPT1 and friends with or without an
    # extension, so both spellings are checked and prefixed out of the way.
    reserved = (stem if dot else name).upper() in _WINDOWS_RESERVED
    if reserved:
        name = f"file-{name}"

    if len(name) > MAX_FILENAME_LENGTH:
        stem, dot, suffix = name.rpartition(".")
        keep = MAX_FILENAME_LENGTH - len(suffix) - len(dot)
        name = f"{stem[:keep]}{dot}{suffix}"

    return name


def allowed_extensions() -> list[str]:
    return sorted(ext for info in FORMATS.values() for ext in info.extensions)


def validate_upload(*, filename: str | None, head: bytes) -> ValidatedUpload | UploadRejected:
    """Decide whether these bytes may be stored, and as what.

    ``head`` is the first :data:`~app.utils.file_types.SNIFF_LENGTH` bytes.
    The caller must not have read the whole body to get here.
    """
    safe_name = sanitise_filename(filename)
    extension = PurePosixPath(safe_name).suffix.lower()

    if not extension:
        return UploadRejected(
            reason="missing_extension",
            detail=(
                f"The file has no extension. Accepted types: {', '.join(allowed_extensions())}."
            ),
        )

    declared = format_for_extension(extension)
    if declared is None:
        return UploadRejected(
            reason="unsupported_type",
            detail=(
                f"'{extension}' files are not supported. Accepted types: "
                f"{', '.join(allowed_extensions())}."
            ),
        )

    if not head:
        return UploadRejected(reason="empty_file", detail="The file is empty.")

    sniffed = sniff_format(head[:SNIFF_LENGTH])
    if sniffed is None:
        return UploadRejected(
            reason="unrecognised_content",
            detail=(
                "The file content is not a PDF, Word document or text file, whatever its name says."
            ),
        )

    if not is_consistent(declared, sniffed):
        # The interesting case: a .pdf that is really something else. Say so
        # plainly rather than failing later inside the extractor.
        return UploadRejected(
            reason="content_mismatch",
            detail=(
                f"The file is named '{safe_name}' but its contents are not "
                f"{declared.value}. Rename it or upload the right file."
            ),
        )

    # Markdown and plain text share a signature, so the extension — already
    # allow-listed — decides which of the two this is.
    resolved = declared if sniffed is FileFormat.PLAIN_TEXT else sniffed
    return ValidatedUpload(
        filename=safe_name,
        file_format=resolved,
        content_type=FORMATS[resolved].content_type,
    )
