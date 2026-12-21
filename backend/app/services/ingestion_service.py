"""Turning an extracted document into a searchable corpus.

Chunking and embedding sit in the service layer, not the AI layer, because
neither is an AI concern in the sense the import contract cares about: there
is no model call, no prompt, and nothing that needs a credential. The
embedder arrives as an injected :class:`~app.rag.embeddings.base.Embedder`,
so this is testable against the deterministic backend with no network.

Re-ingestion is destructive by design. A document's old chunks are deleted
before new ones are written, inside the same transaction. Appending would
leave two generations of chunks in one index, both citable, differing in
text — and a user shown the stale half would have no way to tell.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.models.document import Document, DocumentPage
from app.models.enums import ChunkStatus, PaginationFidelity
from app.models.rag import DocumentChunk
from app.rag.chunking import Chunk, ChunkingConfig, chunk_pages
from app.rag.embeddings.base import Embedder, EmbeddingError
from app.rag.extraction.base import ExtractedPage

logger = get_logger(__name__)

#: Shown to the user when embedding fails. The underlying error goes to the
#: log: an embedder can echo the text it choked on, and that text is the
#: document's confidential content.
GENERIC_INDEXING_FAILURE = (
    "This document was read successfully but could not be added to the "
    "search index. It will not appear in answers until indexing succeeds."
)


@dataclass(frozen=True, slots=True)
class IngestionResult:
    chunk_count: int
    embedding_model: str
    status: ChunkStatus
    error: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.status is ChunkStatus.INDEXED


class IngestionService:
    """Chunks and embeds one document at a time.

    Not tenant-scoped, and deliberately so: it runs in the worker, where
    there is no user and no request. The ids it is given came from our own
    enqueue, and the authorisation decision was made before the job existed.
    Every row it writes still carries the document's ``organization_id``, so
    what it produces is scoped even though what it reads is not.
    """

    def __init__(
        self,
        session: AsyncSession,
        *,
        embedder: Embedder,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.embedder = embedder
        self.settings = settings or get_settings()

    @property
    def chunking_config(self) -> ChunkingConfig:
        return ChunkingConfig(
            size_chars=self.settings.chunk_size_chars,
            overlap_chars=self.settings.chunk_overlap_chars,
            min_chars=self.settings.chunk_min_chars,
        )

    async def ingest(self, document: Document) -> IngestionResult:
        """Index one document, replacing anything indexed before.

        Returns rather than raises on an embedding failure: the caller is a
        worker that must still mark the document's state, and an exception
        escaping here would leave the row claiming to be mid-indexing
        forever.
        """
        document.indexing_status = ChunkStatus.CHUNKING.value
        document.indexing_error = None

        pages = await self._load_pages(document.id)
        fidelity = PaginationFidelity(document.pagination_fidelity or PaginationFidelity.NONE.value)
        chunks = chunk_pages(pages, fidelity, self.chunking_config)

        await self._clear(document.id)

        if not chunks:
            # A scanned PDF with no text layer lands here. Indexed-with-zero
            # is the honest state: the pipeline ran and there was nothing to
            # index. Calling it a failure would send someone hunting a bug.
            return await self._finish(document, chunks=0, status=ChunkStatus.INDEXED)

        document.indexing_status = ChunkStatus.EMBEDDING.value
        try:
            vectors = await self._embed([chunk.text for chunk in chunks])
        except EmbeddingError as exc:
            logger.warning(
                "document_indexing_failed",
                document_id=str(document.id),
                error_type=type(exc).__name__,
                detail=str(exc)[:500],
            )
            return await self._finish(
                document,
                chunks=0,
                status=ChunkStatus.FAILED,
                error=GENERIC_INDEXING_FAILURE,
            )

        for chunk, vector in zip(chunks, vectors, strict=True):
            self.session.add(self._row(document, chunk, vector))
        await self.session.flush()

        logger.info(
            "document_indexed",
            document_id=str(document.id),
            chunks=len(chunks),
            embedding_model=self.embedder.model_id,
            # Surfaced because it changes what retrieval can do: a lexical
            # stand-in matches words, not meaning, and an operator reading
            # these logs should be able to see which one produced the index.
            carries_semantics=self.embedder.carries_semantics,
        )
        return await self._finish(document, chunks=len(chunks), status=ChunkStatus.INDEXED)

    async def clear(self, document_id: uuid.UUID) -> int:
        """Remove a document's chunks, e.g. when the document is deleted."""
        return await self._clear(document_id)

    # ------------------------------------------------------------- internals

    async def _load_pages(self, document_id: uuid.UUID) -> list[ExtractedPage]:
        stmt = (
            select(DocumentPage)
            .where(DocumentPage.document_id == document_id)
            .order_by(DocumentPage.page_number)
        )
        rows = (await self.session.execute(stmt)).scalars().all()
        return [ExtractedPage(page_number=row.page_number, text=row.text) for row in rows]

    async def _clear(self, document_id: uuid.UUID) -> int:
        result = await self.session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        """Embed in batches.

        Batched because the real backend holds the whole batch in memory at
        once; a 400-page specification embedded in one call is a predictable
        way to exhaust a worker container.
        """
        size = max(1, self.settings.embedding_batch_size)
        vectors: list[list[float]] = []
        for start in range(0, len(texts), size):
            vectors.extend(await self.embedder.embed_documents(texts[start : start + size]))
        if len(vectors) != len(texts):
            raise EmbeddingError(
                f"Embedder returned {len(vectors)} vectors for {len(texts)} chunks."
            )
        return vectors

    def _row(self, document: Document, chunk: Chunk, vector: list[float]) -> DocumentChunk:
        return DocumentChunk(
            organization_id=document.organization_id,
            project_id=document.project_id,
            document_id=document.id,
            chunk_index=chunk.index,
            text=chunk.text,
            character_count=chunk.character_count,
            page_start=chunk.page_start,
            page_end=chunk.page_end,
            pagination_fidelity=chunk.pagination.value,
            embedding=vector,
            embedding_model=self.embedder.model_id,
            content_hash=hashlib.sha256(chunk.text.encode("utf-8")).hexdigest(),
        )

    async def _finish(
        self,
        document: Document,
        *,
        chunks: int,
        status: ChunkStatus,
        error: str | None = None,
    ) -> IngestionResult:
        document.indexing_status = status.value
        document.chunk_count = chunks
        document.embedding_model = self.embedder.model_id if chunks else None
        document.indexed_at = datetime.now(UTC) if status is ChunkStatus.INDEXED else None
        document.indexing_error = error
        await self.session.flush()
        return IngestionResult(
            chunk_count=chunks,
            embedding_model=self.embedder.model_id,
            status=status,
            error=error,
        )
