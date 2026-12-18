"""Document endpoints.

Routes stay thin: validate, delegate, serialise. Authorisation lives in
:class:`~app.services.document_service.DocumentService`, tenant scoping in the
repositories.

Two things here are not boilerplate and are commented where they happen: the
upload commits before enqueueing (or the worker races the transaction), and
the status stream authenticates differently from every other route (because
``EventSource`` cannot send headers).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, File, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from sse_starlette.sse import EventSourceResponse

from app.api.deps import (
    AuthContextDep,
    CorrelationIdDep,
    SessionDep,
    SettingsDep,
    SseAuthContextDep,
    StorageDep,
)
from app.core.logging import get_logger
from app.database.session import session_scope
from app.models.document import Document
from app.models.enums import DocumentKind, DocumentStatus
from app.schemas.document import (
    DocumentListResponse,
    DocumentPageResponse,
    DocumentPagesResponse,
    DocumentResponse,
    DocumentStats,
    DocumentStatusEvent,
    DocumentSummary,
    DocumentUpdate,
    ProcessingJobResponse,
)
from app.services.document_service import DocumentService
from app.workers.document_tasks import process_document_task

logger = get_logger(__name__)

router = APIRouter(prefix="/projects/{project_id}/documents", tags=["documents"])
#: Routes addressed by document id alone. Mounted separately so a document
#: never needs its project id in the URL to be fetched — the service resolves
#: the project from the row and authorises against it.
document_router = APIRouter(prefix="/documents", tags=["documents"])

#: How often the status stream re-reads the row. Low enough to feel live,
#: high enough that a hundred open streams are not a load problem.
POLL_SECONDS = 1.5
#: Streams are closed after this long. An abandoned browser tab should not
#: hold a connection open indefinitely.
STREAM_TIMEOUT_SECONDS = 600.0


@router.post(
    "",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a document",
)
async def upload_document(
    project_id: uuid.UUID,
    context: AuthContextDep,
    session: SessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    correlation_id: CorrelationIdDep,
    file: Annotated[UploadFile, File(description="BRD/SRS/FRD as PDF, DOCX, MD or TXT")],
    kind: Annotated[DocumentKind, Query()] = DocumentKind.OTHER,
) -> DocumentResponse:
    service = DocumentService(session, context, storage)
    document = await service.upload(
        project_id=project_id,
        filename=file.filename,
        stream=_chunks(file),
        max_bytes=settings.max_upload_size_bytes,
        kind=kind,
        correlation_id=correlation_id,
    )
    job = await service.queue_processing(document)
    document_id, job_id = document.id, job.id

    # Commit *before* enqueueing. The request session otherwise commits only
    # after the response is sent, so a fast worker could pick the job up and
    # find no row to process.
    await session.commit()

    try:
        await process_document_task.kiq(str(document_id), str(job_id))
    except Exception as exc:  # noqa: BLE001 - Redis down must not lose the upload
        # The document is stored and recorded as PENDING; "reprocess" is the
        # way back. Failing the request here would discard a successful
        # upload over a broker problem.
        logger.warning("enqueue_failed", document_id=str(document_id), error=str(exc))

    # The engine runs with expire_on_commit=False, so instances in this
    # session still hold the state we wrote rather than the state that is
    # now committed. Expire them so the response describes the row as it
    # actually stands — normally still PENDING, since the worker has only
    # just been handed the job.
    session.expire_all()
    return await _reload(service, document_id)


async def _chunks(file: UploadFile, size: int = 64 * 1024) -> AsyncIterator[bytes]:
    """Yield the upload in chunks.

    Streaming rather than ``await file.read()`` is what makes the size cap in
    the storage layer meaningful: the limit is hit while reading, not after a
    whole file is already resident.
    """
    while chunk := await file.read(size):
        yield chunk


@router.get("", response_model=DocumentListResponse, summary="List documents")
async def list_documents(
    project_id: uuid.UUID,
    context: AuthContextDep,
    session: SessionDep,
    storage: StorageDep,
    status_filter: Annotated[DocumentStatus | None, Query(alias="status")] = None,
    kind: Annotated[DocumentKind | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DocumentListResponse:
    service = DocumentService(session, context, storage)
    items, total = await service.list_documents(
        project_id=project_id,
        status=status_filter,
        kind=kind,
        search=search,
        limit=limit,
        offset=offset,
    )
    return DocumentListResponse(
        items=[DocumentSummary.model_validate(d, from_attributes=True) for d in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/stats", response_model=DocumentStats, summary="Document counters")
async def document_stats(
    project_id: uuid.UUID,
    context: AuthContextDep,
    session: SessionDep,
    storage: StorageDep,
) -> DocumentStats:
    service = DocumentService(session, context, storage)
    return DocumentStats(**await service.stats(project_id))


@document_router.get("/{document_id}", response_model=DocumentResponse, summary="Document detail")
async def get_document(
    document_id: uuid.UUID,
    context: AuthContextDep,
    session: SessionDep,
    storage: StorageDep,
) -> DocumentResponse:
    service = DocumentService(session, context, storage)
    return _to_response(await service.get_document(document_id))


@document_router.get(
    "/{document_id}/pages",
    response_model=DocumentPagesResponse,
    summary="Extracted pages",
)
async def get_document_pages(
    document_id: uuid.UUID,
    context: AuthContextDep,
    session: SessionDep,
    storage: StorageDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DocumentPagesResponse:
    service = DocumentService(session, context, storage)
    document, pages = await service.get_pages(document_id, limit=limit, offset=offset)
    return DocumentPagesResponse(
        document_id=document.id,
        # Travels with the pages on purpose: a caller rendering "page 3" must
        # be able to say whether that is a real page or an approximation.
        pagination_fidelity=document.fidelity,
        total_pages=document.page_count or 0,
        items=[DocumentPageResponse.model_validate(p, from_attributes=True) for p in pages],
        limit=limit,
        offset=offset,
    )


@document_router.get("/{document_id}/content", summary="Download the original file")
async def download_document(
    document_id: uuid.UUID,
    context: AuthContextDep,
    session: SessionDep,
    storage: StorageDep,
) -> StreamingResponse:
    service = DocumentService(session, context, storage)
    document, stream = await service.open_content(document_id)
    return StreamingResponse(
        stream,
        media_type=document.content_type,
        headers={
            # `attachment` rather than `inline`: an uploaded HTML-ish file
            # rendered in our origin would be stored XSS. Downloading it is
            # the only safe default.
            "Content-Disposition": f'attachment; filename="{_ascii_filename(document.filename)}"',
            "Content-Length": str(document.size_bytes),
            "X-Content-Type-Options": "nosniff",
        },
    )


@document_router.patch(
    "/{document_id}", response_model=DocumentResponse, summary="Reclassify a document"
)
async def update_document(
    document_id: uuid.UUID,
    payload: DocumentUpdate,
    context: AuthContextDep,
    session: SessionDep,
    storage: StorageDep,
    correlation_id: CorrelationIdDep,
) -> DocumentResponse:
    service = DocumentService(session, context, storage)
    if payload.kind is not None:
        await service.update_kind(document_id, payload.kind, correlation_id=correlation_id)
    return _to_response(await service.get_document(document_id))


@document_router.delete(
    "/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a document",
)
async def delete_document(
    document_id: uuid.UUID,
    context: AuthContextDep,
    session: SessionDep,
    storage: StorageDep,
    correlation_id: CorrelationIdDep,
) -> None:
    service = DocumentService(session, context, storage)
    await service.delete_document(document_id, correlation_id=correlation_id)


@document_router.post(
    "/{document_id}/reprocess",
    response_model=ProcessingJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Retry extraction",
)
async def reprocess_document(
    document_id: uuid.UUID,
    context: AuthContextDep,
    session: SessionDep,
    storage: StorageDep,
    correlation_id: CorrelationIdDep,
) -> ProcessingJobResponse:
    service = DocumentService(session, context, storage)
    _, job = await service.reprocess(document_id, correlation_id=correlation_id)
    response = ProcessingJobResponse.model_validate(job, from_attributes=True)

    # Same ordering requirement as upload: commit, then enqueue.
    await session.commit()
    await process_document_task.kiq(str(document_id), str(job.id))
    return response


@document_router.get("/{document_id}/events", summary="Live processing status (SSE)")
async def document_events(
    document_id: uuid.UUID,
    request: Request,
    context: SseAuthContextDep,
    session: SessionDep,
    storage: StorageDep,
) -> EventSourceResponse:
    """Stream status changes until the document settles.

    The permission check happens once, here, on the request session. The
    stream itself then opens a short-lived session per poll rather than
    holding a pooled connection open for the life of the subscription.
    """
    service = DocumentService(session, context, storage)
    document = await service.get_document(document_id)
    organization_id = context.organization_id

    async def publish() -> AsyncIterator[dict[str, str]]:
        yield _event(document)
        last = document.status
        waited = 0.0
        while waited < STREAM_TIMEOUT_SECONDS:
            if await request.is_disconnected():
                return
            await asyncio.sleep(POLL_SECONDS)
            waited += POLL_SECONDS

            async with session_scope() as poll_session:
                current = await poll_session.get(Document, document_id)
            if current is None or current.organization_id != organization_id:
                return
            if current.status != last:
                last = current.status
                yield _event(current)
            if last in (DocumentStatus.READY.value, DocumentStatus.FAILED.value):
                return

    return EventSourceResponse(publish())


def _event(document: Document) -> dict[str, str]:
    payload = DocumentStatusEvent(
        document_id=document.id,
        status=DocumentStatus(document.status),
        page_count=document.page_count,
        pagination_fidelity=document.fidelity,
        has_text_layer=document.has_text_layer,
        error_message=document.error_message,
    )
    return {"event": "status", "data": payload.model_dump_json()}


def _to_response(document: Document) -> DocumentResponse:
    return DocumentResponse.model_validate(document, from_attributes=True)


async def _reload(service: DocumentService, document_id: uuid.UUID) -> DocumentResponse:
    return _to_response(await service.get_document(document_id))


def _ascii_filename(filename: str) -> str:
    """Make a filename safe to put in a header.

    A quote or newline in this value would let an uploader inject header
    content. Non-ASCII is dropped rather than escaped because the fallback
    only has to be usable, not faithful.
    """
    cleaned = "".join(c for c in filename if c.isascii() and c.isprintable())
    cleaned = cleaned.replace('"', "").replace("\\", "")
    return cleaned or "document"
