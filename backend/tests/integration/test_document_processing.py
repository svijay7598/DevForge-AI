"""The worker's own behaviour: failure handling and re-processing.

These call :func:`process_document` directly — the same function the taskiq
task wraps — because what is under test is how the worker records outcomes,
not how a job reaches it.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.database.session import session_scope
from app.models.document import Document, DocumentProcessingJob
from app.models.enums import DocumentStatus, ProcessingJobStatus
from app.workers.document_tasks import GENERIC_FAILURE, process_document
from tests.integration.helpers import Account, create_project, register

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "documents"


@pytest.fixture
async def uploaded(
    document_client: AsyncClient,
) -> tuple[Account, str, uuid.UUID]:
    account = await register(
        document_client, email="worker@acme.example.com", organization_name="Acme"
    )
    project = await create_project(document_client, account, "Payments")
    created = await document_client.post(
        f"/api/v1/projects/{project['id']}/documents",
        files={"file": ("spec.md", b"# Spec\n", "text/markdown")},
        headers=account.auth,
    )
    assert created.status_code == 201, created.text
    return account, project["id"], uuid.UUID(created.json()["id"])


async def _queue(document_id: uuid.UUID) -> uuid.UUID:
    """Add a fresh QUEUED job the way the service does."""
    async with session_scope() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        job = DocumentProcessingJob(
            organization_id=document.organization_id,
            document_id=document_id,
            status=ProcessingJobStatus.QUEUED.value,
            attempt=99,
        )
        session.add(job)
        await session.flush()
        return job.id


async def _reload(document_id: uuid.UUID) -> Document:
    async with session_scope() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await session.refresh(document)
        return document


class TestFailureHandling:
    async def test_a_missing_file_fails_the_document_not_the_worker(
        self, uploaded: tuple[Account, str, uuid.UUID], document_storage
    ) -> None:
        _, _, document_id = uploaded
        document = await _reload(document_id)
        await document_storage.delete(document.storage_key)

        job_id = await _queue(document_id)
        async with session_scope() as session:
            result = await process_document(
                session,
                document_id=document_id,
                job_id=job_id,
                storage=document_storage,
            )
        assert result is DocumentStatus.FAILED

        document = await _reload(document_id)
        assert document.status == DocumentStatus.FAILED.value
        assert "missing" in (document.error_message or "").lower()

    async def test_a_parser_failure_does_not_leak_document_content(
        self,
        uploaded: tuple[Account, str, uuid.UUID],
        document_storage,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A parser error can quote the bytes it choked on.

        Those bytes are confidential customer content, so the user-facing
        message is generic and the detail goes only to the log.
        """
        secret = "ACCOUNT 4111111111111111"

        def exploding(data: bytes, file_format: object) -> object:
            raise RuntimeError(f"bad byte near {secret}")

        monkeypatch.setattr("app.workers.document_tasks.extract", exploding, raising=True)

        _, _, document_id = uploaded
        job_id = await _queue(document_id)
        async with session_scope() as session:
            await process_document(
                session,
                document_id=document_id,
                job_id=job_id,
                storage=document_storage,
            )

        document = await _reload(document_id)
        assert document.status == DocumentStatus.FAILED.value
        assert document.error_message == GENERIC_FAILURE
        assert secret not in (document.error_message or "")

    async def test_the_failed_job_is_recorded_with_an_end_time(
        self, uploaded: tuple[Account, str, uuid.UUID], document_storage
    ) -> None:
        _, _, document_id = uploaded
        document = await _reload(document_id)
        await document_storage.delete(document.storage_key)

        job_id = await _queue(document_id)
        async with session_scope() as session:
            await process_document(
                session,
                document_id=document_id,
                job_id=job_id,
                storage=document_storage,
            )

        async with session_scope() as session:
            job = await session.get(DocumentProcessingJob, job_id)
            assert job is not None
            assert job.status == ProcessingJobStatus.FAILED.value
            assert job.started_at is not None
            assert job.finished_at is not None

    async def test_a_deleted_document_is_skipped_quietly(self, document_storage) -> None:
        """The job outlived its document. Not an error; nothing to retry."""
        async with session_scope() as session:
            result = await process_document(
                session,
                document_id=uuid.uuid4(),
                job_id=uuid.uuid4(),
                storage=document_storage,
            )
        assert result is DocumentStatus.FAILED


class TestScannedDocuments:
    async def test_a_pdf_with_no_text_layer_succeeds_but_says_so(
        self, document_client: AsyncClient
    ) -> None:
        """A scan parsed fine; it simply contains pictures of words.

        Reporting that as a failure would send the user hunting for a
        corrupt file. Reporting it as a clean success would leave them
        wondering why retrieval finds nothing.
        """
        account = await register(
            document_client, email="scans@acme.example.com", organization_name="Acme"
        )
        project = await create_project(document_client, account, "Payments")
        created = await document_client.post(
            f"/api/v1/projects/{project['id']}/documents",
            files={
                "file": (
                    "scan.pdf",
                    (FIXTURES / "no_text_layer.pdf").read_bytes(),
                    "application/pdf",
                )
            },
            headers=account.auth,
        )
        assert created.status_code == 201, created.text

        detail = await document_client.get(
            f"/api/v1/documents/{created.json()['id']}", headers=account.auth
        )
        body = detail.json()
        assert body["status"] == "ready"
        assert body["has_text_layer"] is False
        assert body["page_count"] == 2
        assert "scanned" in body["error_message"].lower()


class TestReprocessing:
    async def test_a_second_run_replaces_rather_than_appends_pages(
        self, document_client: AsyncClient
    ) -> None:
        account = await register(
            document_client, email="retry@acme.example.com", organization_name="Acme"
        )
        project = await create_project(document_client, account, "Payments")
        created = await document_client.post(
            f"/api/v1/projects/{project['id']}/documents",
            files={
                "file": (
                    "three_pages.pdf",
                    (FIXTURES / "three_pages.pdf").read_bytes(),
                    "application/pdf",
                )
            },
            headers=account.auth,
        )
        document_id = created.json()["id"]

        for _ in range(3):
            retry = await document_client.post(
                f"/api/v1/documents/{document_id}/reprocess", headers=account.auth
            )
            assert retry.status_code == 202, retry.text

        pages = await document_client.get(
            f"/api/v1/documents/{document_id}/pages", headers=account.auth
        )
        numbers = [p["page_number"] for p in pages.json()["items"]]
        assert numbers == [1, 2, 3], "re-extraction must not duplicate page numbers"
