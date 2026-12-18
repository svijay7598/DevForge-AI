"""Local document storage: the size cap, the generated key, the cleanup."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.storage.base import StorageError
from app.storage.local import LocalDocumentStorage, UploadTooLargeError

ORG = uuid.uuid4()
PROJECT = uuid.uuid4()


async def stream(*chunks: bytes) -> AsyncIterator[bytes]:
    for chunk in chunks:
        yield chunk


def files_under(root: Path) -> list[Path]:
    """Every file beneath ``root``.

    A module-level helper rather than an inline comprehension: walking the
    filesystem is blocking, and doing it inside an async test is the pattern
    ruff's ASYNC240 exists to catch.
    """
    return [path for path in root.rglob("*") if path.is_file()]


@pytest.fixture
def storage(tmp_path: Path) -> LocalDocumentStorage:
    return LocalDocumentStorage(tmp_path)


class TestSave:
    async def test_stores_bytes_and_reports_size_and_checksum(
        self, storage: LocalDocumentStorage
    ) -> None:
        stored = await storage.save(
            organization_id=ORG,
            project_id=PROJECT,
            content=stream(b"hello ", b"world"),
            max_bytes=1024,
        )
        assert stored.size_bytes == 11
        # sha256("hello world")
        assert stored.checksum == (
            "b94d27b9934d3e08a52e52d7da7dabfac484efe37a5380ee9088f7ace2efcde9"
        )
        assert await storage.read(stored.key) == b"hello world"

    async def test_the_key_contains_no_part_of_a_filename(
        self, storage: LocalDocumentStorage
    ) -> None:
        """Traversal is removed rather than filtered: nothing to traverse."""
        stored = await storage.save(
            organization_id=ORG,
            project_id=PROJECT,
            content=stream(b"data"),
            max_bytes=1024,
        )
        assert stored.key.startswith(f"{ORG}/{PROJECT}/")
        assert ".." not in stored.key

    async def test_two_identical_uploads_get_distinct_keys(
        self, storage: LocalDocumentStorage
    ) -> None:
        first = await storage.save(
            organization_id=ORG, project_id=PROJECT, content=stream(b"x"), max_bytes=16
        )
        second = await storage.save(
            organization_id=ORG, project_id=PROJECT, content=stream(b"x"), max_bytes=16
        )
        assert first.key != second.key
        assert first.checksum == second.checksum

    async def test_the_cap_is_enforced_while_streaming(self, storage: LocalDocumentStorage) -> None:
        """The chunk that crosses the limit aborts it — not a later check.

        A post-hoc length check would mean the whole body is resident
        first, which is the denial of service this guards against.
        """
        consumed: list[int] = []

        async def counting() -> AsyncIterator[bytes]:
            for index in range(100):
                consumed.append(index)
                yield b"a" * 10

        with pytest.raises(UploadTooLargeError):
            await storage.save(
                organization_id=ORG,
                project_id=PROJECT,
                content=counting(),
                max_bytes=25,
            )
        assert len(consumed) == 3, "should stop as soon as the cap is passed"

    async def test_an_aborted_upload_leaves_no_partial_file(
        self, storage: LocalDocumentStorage, tmp_path: Path
    ) -> None:
        """A partial file would be indistinguishable from a real document."""
        with pytest.raises(UploadTooLargeError):
            await storage.save(
                organization_id=ORG,
                project_id=PROJECT,
                content=stream(b"a" * 100),
                max_bytes=10,
            )
        assert files_under(tmp_path) == []

    async def test_a_failing_producer_also_cleans_up(
        self, storage: LocalDocumentStorage, tmp_path: Path
    ) -> None:
        """A client disconnect mid-upload must not leave litter."""

        async def broken() -> AsyncIterator[bytes]:
            yield b"partial"
            raise ConnectionResetError("client went away")

        with pytest.raises(ConnectionResetError):
            await storage.save(
                organization_id=ORG,
                project_id=PROJECT,
                content=broken(),
                max_bytes=1024,
            )
        assert files_under(tmp_path) == []

    async def test_an_empty_upload_is_refused(self, storage: LocalDocumentStorage) -> None:
        with pytest.raises(StorageError):
            await storage.save(
                organization_id=ORG,
                project_id=PROJECT,
                content=stream(b""),
                max_bytes=1024,
            )


class TestReadAndDelete:
    async def test_open_streams_the_content_back(self, storage: LocalDocumentStorage) -> None:
        stored = await storage.save(
            organization_id=ORG,
            project_id=PROJECT,
            content=stream(b"page one"),
            max_bytes=1024,
        )
        chunks = [chunk async for chunk in await storage.open(stored.key)]
        assert b"".join(chunks) == b"page one"

    async def test_reading_a_missing_key_raises(self, storage: LocalDocumentStorage) -> None:
        with pytest.raises(StorageError):
            await storage.read(f"{ORG}/{PROJECT}/does-not-exist")

    async def test_delete_removes_the_bytes(self, storage: LocalDocumentStorage) -> None:
        """Delete must really delete: a soft delete of the row is not enough."""
        stored = await storage.save(
            organization_id=ORG,
            project_id=PROJECT,
            content=stream(b"confidential"),
            max_bytes=1024,
        )
        await storage.delete(stored.key)
        with pytest.raises(StorageError):
            await storage.read(stored.key)

    async def test_deleting_twice_is_not_an_error(self, storage: LocalDocumentStorage) -> None:
        await storage.delete(f"{ORG}/{PROJECT}/never-existed")

    @pytest.mark.parametrize(
        "key",
        ["../escape", "../../etc/passwd", "a/../../../outside"],
    )
    async def test_a_key_that_escapes_the_root_is_refused(
        self, storage: LocalDocumentStorage, key: str
    ) -> None:
        """Keys are generated, so this should be unreachable.

        It is checked anyway: a bad migration or a hand-edited row must
        produce an exception, not a read of an arbitrary host file.
        """
        with pytest.raises(StorageError):
            await storage.read(key)


class TestStorageRoot:
    def test_a_relative_path_resolves_against_the_repo_not_the_cwd(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The API and the worker must agree on where files live.

        They are started from different working directories in the compose
        stack, so resolving ``./storage/documents`` against the cwd would
        quietly give them two different roots — and every download would
        404 for files the other one wrote.
        """
        from app.core.config import get_settings
        from app.storage.factory import storage_root

        monkeypatch.setenv("UPLOAD_STORAGE_PATH", "./storage/documents")
        get_settings.cache_clear()
        root = storage_root()
        assert root.is_absolute()
        assert root.parts[-2:] == ("storage", "documents")

    def test_an_absolute_path_is_taken_as_given(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from app.core.config import get_settings
        from app.storage.factory import storage_root

        monkeypatch.setenv("UPLOAD_STORAGE_PATH", str(tmp_path / "uploads"))
        get_settings.cache_clear()
        assert storage_root() == tmp_path / "uploads"


class TestDownloadFilenameHeader:
    @pytest.mark.parametrize(
        "raw",
        ['spec".pdf', "spec\r\nX-Injected: 1.pdf", "spec\\.pdf"],
    )
    def test_quotes_and_newlines_cannot_reach_the_header(self, raw: str) -> None:
        """A filename in Content-Disposition is attacker-influenced text.

        A quote would end the parameter early; a newline would start a new
        header. Neither may survive.
        """
        from app.api.v1.documents import _ascii_filename

        result = _ascii_filename(raw)
        assert '"' not in result
        assert "\\" not in result
        assert "\r" not in result and "\n" not in result

    def test_a_name_with_nothing_usable_falls_back(self) -> None:
        from app.api.v1.documents import _ascii_filename

        assert _ascii_filename("\u4ed5\u69d8\u66f8") == "document"
