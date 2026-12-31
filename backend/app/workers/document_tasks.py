"""Background extraction of uploaded documents.

Extraction runs here rather than in the request for two reasons. A large PDF
takes tens of seconds, which is not a thing to hold an HTTP connection open
for. And extraction parses attacker-supplied bytes with third-party C
libraries — the blast radius of a parser bug should be a worker process, not
the process serving every other tenant's requests.

The task is deliberately thin: :func:`process_document` does the work and
takes a session, so the whole path is testable without a broker or Redis.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.database.session import session_scope
from app.models.document import Document, DocumentPage, DocumentProcessingJob
from app.models.enums import (
    ChunkStatus,
    DocumentStatus,
    PaginationFidelity,
    ProcessingJobStatus,
)
from app.rag.embeddings.base import Embedder
from app.rag.embeddings.factory import get_embedder
from app.rag.extraction import ExtractedPage, ExtractionError, extract
from app.services.ingestion_service import (
    GENERIC_INDEXING_FAILURE,
    IngestionResult,
    IngestionService,
)
from app.storage.base import DocumentStorage, StorageError
from app.storage.factory import get_document_storage
from app.utils.file_types import FileFormat
from app.workers.broker import broker

logger = get_logger(__name__)

#: Shown to the user when something fails in a way we do not want to
#: describe. Parser tracebacks can echo file content, and file content is
#: confidential — so the detail goes to the log, not to the response.
GENERIC_FAILURE = (
    "This document could not be processed. The file may be corrupt or in an "
    "unsupported variant of its format."
)


@broker.task(task_name="documents.process")
async def process_document_task(document_id: str, job_id: str) -> str:
    """Broker entry point. Owns its own session; the request's is long gone."""
    async with session_scope() as session:
        status = await process_document(
            session,
            document_id=uuid.UUID(document_id),
            job_id=uuid.UUID(job_id),
            storage=get_document_storage(),
            embedder=get_embedder(),
        )
    return status.value


async def process_document(
    session: AsyncSession,
    *,
    document_id: uuid.UUID,
    job_id: uuid.UUID,
    storage: DocumentStorage,
    embedder: Embedder | None = None,
) -> DocumentStatus:
    """Extract one document's text and record the outcome.

    Queries are **not** tenant-scoped here, and that is correct: the worker
    is not acting for a user, and the ids it was handed came from our own
    enqueue rather than from a request. The authorisation decision was made
    before the job was created.
    """
    document = await session.get(Document, document_id)
    job = await session.get(DocumentProcessingJob, job_id)
    if document is None or job is None:
        # The document was deleted between enqueue and pickup. Nothing to do,
        # and nothing wrong — do not retry.
        logger.info("processing_skipped_missing", document_id=str(document_id))
        return DocumentStatus.FAILED

    document.status = DocumentStatus.PROCESSING.value
    document.error_message = None
    job.status = ProcessingJobStatus.RUNNING.value
    job.started_at = datetime.now(UTC)
    # Committed before the slow part so a client polling status, or watching
    # the SSE stream, sees PROCESSING rather than a PENDING row that appears
    # stuck for half a minute.
    await session.commit()

    try:
        data = await storage.read(document.storage_key)
        extracted = extract(data, FileFormat(document.file_format))
    except StorageError as exc:
        return await _fail(
            session,
            document,
            job,
            message="The stored file for this document is missing.",
            log_detail=str(exc),
        )
    except ExtractionError as exc:
        # Safe to surface: our own messages, naming the format problem, with
        # no document content in them.
        return await _fail(session, document, job, message=str(exc), log_detail=str(exc))
    except Exception as exc:  # noqa: BLE001 - a parser may raise anything
        return await _fail(
            session,
            document,
            job,
            message=GENERIC_FAILURE,
            log_detail=f"{type(exc).__name__}: {exc}",
        )

    await _replace_pages(session, document, extracted.pages)

    document.page_count = extracted.page_count
    document.character_count = extracted.character_count
    document.pagination_fidelity = extracted.pagination.value
    document.has_text_layer = extracted.has_text
    document.doc_metadata = dict(extracted.metadata)
    document.processed_at = datetime.now(UTC)
    document.status = DocumentStatus.READY.value
    document.error_message = (
        None
        if extracted.has_text
        else (
            "No selectable text was found. This looks like a scanned document; "
            "text recognition is not available yet."
        )
    )

    job.status = ProcessingJobStatus.SUCCEEDED.value
    job.finished_at = datetime.now(UTC)

    # Indexing runs in the same transaction as extraction, so a document is
    # never committed as READY with chunks from a previous version of its
    # text still in the corpus. It is *not* allowed to fail the job: the
    # extraction genuinely succeeded, the text is readable and downloadable,
    # and only retrieval is affected. The document says so itself through
    # `indexing_status`, which the UI renders.
    ingestion = await _index(session, document, embedder)

    await session.commit()

    logger.info(
        "document_processed",
        document_id=str(document.id),
        pages=extracted.page_count,
        characters=extracted.character_count,
        fidelity=extracted.pagination.value,
        has_text=extracted.has_text,
        chunks=ingestion.chunk_count,
        indexing_status=ingestion.status.value,
    )
    return DocumentStatus.READY


async def _index(
    session: AsyncSession, document: Document, embedder: Embedder | None
) -> IngestionResult:
    """Chunk and embed, surviving anything the embedder throws.

    The broad catch is deliberate. A model backend can raise almost
    anything — a missing weights file, an OOM, a tokeniser assertion — and
    none of those should turn a successfully extracted document into a
    failed one.
    """
    service = IngestionService(session, embedder=embedder or get_embedder())
    try:
        return await service.ingest(document)
    except Exception as exc:  # noqa: BLE001 - see docstring
        logger.warning(
            "document_indexing_error",
            document_id=str(document.id),
            detail=f"{type(exc).__name__}: {exc}"[:500],
        )
        document.indexing_status = ChunkStatus.FAILED.value
        document.indexing_error = GENERIC_INDEXING_FAILURE
        document.chunk_count = 0
        return IngestionResult(
            chunk_count=0,
            embedding_model="",
            status=ChunkStatus.FAILED,
            error=GENERIC_INDEXING_FAILURE,
        )


async def _replace_pages(
    session: AsyncSession, document: Document, pages: Sequence[ExtractedPage]
) -> None:
    """Write the extracted pages, clearing any from a previous attempt.

    Clearing first is not optional. Appending to an earlier run's rows would
    violate the ``(document_id, page_number)`` unique constraint at best, and
    at worst — if numbering shifted — leave two different texts claiming to
    be page 3.
    """
    existing = await session.execute(
        select(DocumentPage.id).where(DocumentPage.document_id == document.id).limit(1)
    )
    if existing.scalar_one_or_none() is not None:
        for stale in (
            await session.execute(
                select(DocumentPage).where(DocumentPage.document_id == document.id)
            )
        ).scalars():
            await session.delete(stale)
        await session.flush()

    for page in pages:
        session.add(
            DocumentPage(
                organization_id=document.organization_id,
                document_id=document.id,
                page_number=page.page_number,
                text=page.text,
                character_count=len(page.text),
            )
        )
    await session.flush()


async def _fail(
    session: AsyncSession,
    document: Document,
    job: DocumentProcessingJob,
    *,
    message: str,
    log_detail: str,
) -> DocumentStatus:
    """Record a failure the user can read and an engineer can debug.

    ``log_detail`` is the only place the underlying error text goes. It never
    reaches the API response, because a parser error can quote the bytes it
    choked on and those bytes are confidential document content.
    """
    document_id, job_id = document.id, job.id
    await session.rollback()
    # Re-read rather than reuse: the rollback above may have expired these
    # instances, and the row we must now mark FAILED is the committed one.
    document = await session.get(Document, document_id)  # type: ignore[assignment]
    job = await session.get(DocumentProcessingJob, job_id)  # type: ignore[assignment]
    if document is None or job is None:  # pragma: no cover - deleted mid-flight
        return DocumentStatus.FAILED

    document.status = DocumentStatus.FAILED.value
    document.error_message = message
    document.pagination_fidelity = PaginationFidelity.NONE.value
    job.status = ProcessingJobStatus.FAILED.value
    job.error_message = message
    job.finished_at = datetime.now(UTC)
    await session.commit()

    logger.warning(
        "document_processing_failed",
        document_id=str(document.id),
        attempt=job.attempt,
        detail=log_detail,
    )
    return DocumentStatus.FAILED
