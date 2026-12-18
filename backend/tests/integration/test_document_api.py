"""Document upload, processing and retrieval, end to end.

Extraction runs inline here (see the ``document_app`` fixture) but through
the same function the worker calls, so a page number asserted in this file
is a page number the real pipeline produced.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from tests.integration.helpers import Account, create_project, register

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "documents"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


async def upload(
    client: AsyncClient,
    account: Account,
    project_id: str,
    *,
    filename: str,
    content: bytes,
    content_type: str = "application/octet-stream",
    kind: str | None = None,
) -> Any:
    params = {"kind": kind} if kind else None
    return await client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": (filename, content, content_type)},
        params=params,
        headers=account.auth,
    )


@pytest.fixture
async def workspace(document_client: AsyncClient) -> tuple[Account, str]:
    account = await register(
        document_client,
        email="owner@acme.example.com",
        organization_name="Acme",
    )
    project = await create_project(document_client, account, "Payments Platform")
    return account, project["id"]


class TestUpload:
    async def test_a_pdf_uploads_and_becomes_ready(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        response = await upload(
            document_client,
            account,
            project_id,
            filename="three_pages.pdf",
            content=fixture_bytes("three_pages.pdf"),
            content_type="application/pdf",
        )
        assert response.status_code == 201, response.text
        document_id = response.json()["id"]

        # Status is asserted from a fresh read, not from the upload response:
        # processing is asynchronous, so the 201 only promises the file was
        # accepted and queued.
        detail = await document_client.get(f"/api/v1/documents/{document_id}", headers=account.auth)
        body = detail.json()
        assert body["status"] == "ready"
        assert body["page_count"] == 3
        assert body["pagination_fidelity"] == "exact"
        assert body["has_text_layer"] is True
        assert body["error_message"] is None

    async def test_the_stored_content_type_comes_from_the_bytes(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """The client said octet-stream; we recorded what we detected."""
        account, project_id = workspace
        response = await upload(
            document_client,
            account,
            project_id,
            filename="three_pages.pdf",
            content=fixture_bytes("three_pages.pdf"),
            content_type="application/octet-stream",
        )
        assert response.json()["content_type"] == "application/pdf"

    async def test_a_docx_reports_approximate_pagination(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        response = await upload(
            document_client,
            account,
            project_id,
            filename="three_blocks.docx",
            content=fixture_bytes("three_blocks.docx"),
        )
        assert response.status_code == 201, response.text
        detail = await document_client.get(
            f"/api/v1/documents/{response.json()['id']}", headers=account.auth
        )
        assert detail.json()["pagination_fidelity"] == "approximate"

    async def test_an_encrypted_pdf_fails_with_an_actionable_message(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        response = await upload(
            document_client,
            account,
            project_id,
            filename="encrypted.pdf",
            content=fixture_bytes("encrypted.pdf"),
        )
        assert response.status_code == 201
        detail = await document_client.get(
            f"/api/v1/documents/{response.json()['id']}", headers=account.auth
        )
        body = detail.json()
        assert body["status"] == "failed"
        assert "password" in body["error_message"].lower()

    async def test_a_renamed_file_is_rejected_on_its_bytes(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """The whole point of magic-byte validation."""
        account, project_id = workspace
        response = await upload(
            document_client,
            account,
            project_id,
            filename="invoice.pdf",
            content=fixture_bytes("three_blocks.docx"),
            content_type="application/pdf",
        )
        assert response.status_code == 422, response.text
        assert response.headers["content-type"].startswith("application/problem+json")

    async def test_an_unsupported_extension_is_rejected(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        response = await upload(
            document_client,
            account,
            project_id,
            filename="setup.exe",
            content=b"MZ\x90\x00\x03\x00",
        )
        assert response.status_code == 422

    async def test_an_empty_file_is_rejected(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        response = await upload(
            document_client, account, project_id, filename="empty.txt", content=b""
        )
        assert response.status_code == 422

    async def test_an_oversized_upload_is_rejected(
        self,
        document_client: AsyncClient,
        workspace: tuple[Account, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The cap must bite, and nothing may be left behind when it does."""
        from app.core.config import Settings, get_settings

        monkeypatch.setattr(Settings, "max_upload_size_bytes", property(lambda _: 64))
        get_settings.cache_clear()

        account, project_id = workspace
        response = await upload(
            document_client,
            account,
            project_id,
            filename="big.txt",
            content=b"a" * 5000,
        )
        assert response.status_code == 422, response.text

        listing = await document_client.get(
            f"/api/v1/projects/{project_id}/documents", headers=account.auth
        )
        assert listing.json()["total"] == 0

    async def test_uploading_identical_bytes_twice_conflicts(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        content = fixture_bytes("sample.md")
        first = await upload(
            document_client, account, project_id, filename="spec.md", content=content
        )
        assert first.status_code == 201
        second = await upload(
            document_client,
            account,
            project_id,
            filename="spec-copy.md",
            content=content,
        )
        assert second.status_code == 409, second.text

    async def test_a_traversing_filename_is_stored_as_its_basename(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        response = await upload(
            document_client,
            account,
            project_id,
            filename="../../../etc/spec.md",
            content=b"# Spec\n",
        )
        assert response.status_code == 201, response.text
        assert response.json()["filename"] == "spec.md"


class TestPages:
    async def test_pages_come_back_numbered_from_one(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        created = await upload(
            document_client,
            account,
            project_id,
            filename="three_pages.pdf",
            content=fixture_bytes("three_pages.pdf"),
        )
        document_id = created.json()["id"]

        response = await document_client.get(
            f"/api/v1/documents/{document_id}/pages", headers=account.auth
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert [p["page_number"] for p in body["items"]] == [1, 2, 3]
        for page in body["items"]:
            assert f"PAGE {page['page_number']} MARKER" in page["text"]

    async def test_the_fidelity_travels_with_the_pages(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """A client rendering 'page 3' must know how much to trust it."""
        account, project_id = workspace
        created = await upload(
            document_client,
            account,
            project_id,
            filename="three_blocks.docx",
            content=fixture_bytes("three_blocks.docx"),
        )
        response = await document_client.get(
            f"/api/v1/documents/{created.json()['id']}/pages", headers=account.auth
        )
        assert response.json()["pagination_fidelity"] == "approximate"

    async def test_pages_paginate(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        created = await upload(
            document_client,
            account,
            project_id,
            filename="three_pages.pdf",
            content=fixture_bytes("three_pages.pdf"),
        )
        response = await document_client.get(
            f"/api/v1/documents/{created.json()['id']}/pages",
            params={"limit": 1, "offset": 1},
            headers=account.auth,
        )
        body = response.json()
        assert len(body["items"]) == 1
        assert body["items"][0]["page_number"] == 2
        assert body["total_pages"] == 3


class TestDownload:
    async def test_the_original_bytes_come_back_unchanged(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        content = fixture_bytes("three_pages.pdf")
        created = await upload(
            document_client,
            account,
            project_id,
            filename="three_pages.pdf",
            content=content,
        )
        response = await document_client.get(
            f"/api/v1/documents/{created.json()['id']}/content", headers=account.auth
        )
        assert response.status_code == 200
        assert response.content == content

    async def test_downloads_are_attachments_and_do_not_sniff(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """Rendering an uploaded file in our origin would be stored XSS."""
        account, project_id = workspace
        created = await upload(
            document_client,
            account,
            project_id,
            filename="notes.md",
            content=b"# Notes\n<script>alert(1)</script>\n",
        )
        response = await document_client.get(
            f"/api/v1/documents/{created.json()['id']}/content", headers=account.auth
        )
        assert response.headers["content-disposition"].startswith("attachment")
        assert response.headers["x-content-type-options"] == "nosniff"


class TestLifecycle:
    async def test_reclassification_is_the_only_edit(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        created = await upload(
            document_client,
            account,
            project_id,
            filename="spec.md",
            content=b"# Spec\n",
        )
        document_id = created.json()["id"]
        response = await document_client.patch(
            f"/api/v1/documents/{document_id}",
            json={"kind": "srs", "filename": "renamed.md", "checksum": "0" * 64},
            headers=account.auth,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["kind"] == "srs"
        # Fields describing the bytes are not editable, so they are unchanged.
        assert body["filename"] == "spec.md"
        assert body["checksum"] == created.json()["checksum"]

    async def test_delete_removes_the_file_as_well_as_the_row(
        self,
        document_client: AsyncClient,
        workspace: tuple[Account, str],
        document_storage: Any,
    ) -> None:
        """A soft-deleted row with the bytes still on disk is not a delete."""
        from app.storage.base import StorageError

        account, project_id = workspace
        created = await upload(
            document_client,
            account,
            project_id,
            filename="confidential.md",
            content=b"# Salaries\n",
        )
        document_id = created.json()["id"]

        storage_key = await _storage_key(document_id)
        response = await document_client.delete(
            f"/api/v1/documents/{document_id}", headers=account.auth
        )
        assert response.status_code == 204

        with pytest.raises(StorageError):
            await document_storage.read(storage_key)

        gone = await document_client.get(f"/api/v1/documents/{document_id}", headers=account.auth)
        assert gone.status_code == 404

    async def test_reprocessing_does_not_duplicate_pages(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """Appending to an earlier run would make 'page 1' ambiguous."""
        account, project_id = workspace
        created = await upload(
            document_client,
            account,
            project_id,
            filename="three_pages.pdf",
            content=fixture_bytes("three_pages.pdf"),
        )
        document_id = created.json()["id"]

        retry = await document_client.post(
            f"/api/v1/documents/{document_id}/reprocess", headers=account.auth
        )
        assert retry.status_code == 202, retry.text

        pages = await document_client.get(
            f"/api/v1/documents/{document_id}/pages", headers=account.auth
        )
        numbers = [p["page_number"] for p in pages.json()["items"]]
        assert numbers == [1, 2, 3]
        assert len(numbers) == len(set(numbers))

    async def test_every_attempt_is_recorded(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        created = await upload(
            document_client,
            account,
            project_id,
            filename="spec.md",
            content=b"# Spec\n",
        )
        document_id = created.json()["id"]
        await document_client.post(
            f"/api/v1/documents/{document_id}/reprocess", headers=account.auth
        )
        detail = await document_client.get(f"/api/v1/documents/{document_id}", headers=account.auth)
        jobs = detail.json()["jobs"]
        assert len(jobs) == 2
        assert [job["attempt"] for job in jobs] == [1, 2]


class TestListingAndStats:
    async def test_listing_filters_and_counts(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        await upload(
            document_client,
            account,
            project_id,
            filename="brd.md",
            content=b"# BRD\n",
            kind="brd",
        )
        await upload(
            document_client,
            account,
            project_id,
            filename="srs.md",
            content=b"# SRS\n",
            kind="srs",
        )

        everything = await document_client.get(
            f"/api/v1/projects/{project_id}/documents", headers=account.auth
        )
        assert everything.json()["total"] == 2

        filtered = await document_client.get(
            f"/api/v1/projects/{project_id}/documents",
            params={"kind": "brd"},
            headers=account.auth,
        )
        assert filtered.json()["total"] == 1
        assert filtered.json()["items"][0]["filename"] == "brd.md"

        searched = await document_client.get(
            f"/api/v1/projects/{project_id}/documents",
            params={"search": "srs"},
            headers=account.auth,
        )
        assert searched.json()["total"] == 1

    async def test_stats_count_by_status(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        await upload(
            document_client,
            account,
            project_id,
            filename="good.md",
            content=b"# Good\n",
        )
        await upload(
            document_client,
            account,
            project_id,
            filename="locked.pdf",
            content=fixture_bytes("encrypted.pdf"),
        )
        response = await document_client.get(
            f"/api/v1/projects/{project_id}/documents/stats", headers=account.auth
        )
        body = response.json()
        assert body["total_documents"] == 2
        assert body["ready"] == 1
        assert body["failed"] == 1


async def _storage_key(document_id: str) -> str:
    import uuid as _uuid

    from app.database.session import session_scope
    from app.models.document import Document

    async with session_scope() as session:
        document = await session.get(Document, _uuid.UUID(document_id))
        assert document is not None
        return document.storage_key
