"""Similarity search over ``document_chunks``.

Two rules are enforced here rather than left to callers.

**The tenant filter is part of the query, never a step after it.**
``organization_id`` and ``project_id`` are ``WHERE`` predicates on the same
statement as the ``ORDER BY ... <=>``. The alternative — fetch the global
top-k, then drop the rows belonging to other tenants — is wrong twice over:
it reads another tenant's text into this process, and it silently returns
fewer than k results (sometimes zero) whenever a neighbouring project
happens to hold more similar text. Neither failure is visible from the
outside, which is exactly what makes it worth pinning down in code.

Postgres still has to be told to *honour* that filter efficiently. An HNSW
scan walks the graph in distance order and the filter is applied to what it
yields, so a selective filter can exhaust the candidate list before k rows
survive. pgvector >= 0.8's ``hnsw.iterative_scan`` fixes this: the scan
resumes instead of giving up. Correctness never depended on it — the
``WHERE`` clause is in the SQL either way — but recall does.

**A query is only ever compared against vectors from its own model.**
``embedding_model`` is a predicate too. Cosine distance between vectors from
two different embedders is a real number with no meaning, and nothing
downstream could tell that the citations it produced were noise.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.models.document import Document
from app.models.rag import DocumentChunk

#: Values pgvector accepts for ``hnsw.iterative_scan``. Validated rather than
#: interpolated blind: these reach Postgres through ``SET LOCAL``, which takes
#: no bind parameters.
_ITERATIVE_SCAN_MODES = frozenset({"off", "relaxed_order", "strict_order"})

logger = get_logger(__name__)


class VectorStoreError(RuntimeError):
    """Base class for retrieval failures the caller is expected to handle."""


class EmptyCorpusError(VectorStoreError):
    """The project has no indexed chunks at all."""


class EmbeddingSpaceMismatchError(VectorStoreError):
    """The corpus was built by a different embedder than the query uses."""


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    """One candidate passage, with everything a citation needs.

    Carries its own provenance so the answer layer never has to go back to
    the database to render a citation — and so a citation can be written
    down verbatim at answer time, surviving a later deletion of the document.
    """

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_filename: str
    chunk_index: int
    text: str
    page_start: int
    page_end: int
    pagination_fidelity: str
    embedding_model: str
    #: ``None`` when this chunk was found by a lexical arm instead of the
    #: vector index. A keyword rank is not a cosine distance, and coercing
    #: one into this field would make an unmeasured match look like a
    #: perfect one -- 0.0 means "identical".
    distance: float | None = None
    #: Which arms found this chunk, lowest-level provenance for the fusion
    #: step above. Empty from the vector store itself; the retrieval
    #: pipeline fills it in as it merges.
    sources: tuple[str, ...] = ()
    #: The arm's own score, on the arm's own scale: cosine distance for
    #: vector, ``ts_rank_cd`` for keyword, ``word_similarity`` for fuzzy.
    #: Never compared across arms -- that is what rank fusion is for.
    score: float | None = None

    @property
    def similarity(self) -> float | None:
        """Cosine similarity in ``[-1, 1]``, from the cosine *distance*.

        pgvector's ``<=>`` returns ``1 - cosine_similarity``. Exposed as a
        property rather than stored so there is one representation on the
        wire and no chance of the two drifting apart.

        ``None`` for a chunk that never went through the vector index: there
        is no similarity to report, and inventing one would be worse than
        admitting it.
        """
        return None if self.distance is None else 1.0 - self.distance


class PgVectorStore:
    """Similarity search confined to one organisation.

    ``organization_id`` is constructor state, not a method argument, for the
    same reason :class:`~app.repositories.base.TenantScopedRepository` does
    it: there is then no method signature that can be called without it.
    """

    def __init__(
        self,
        session: AsyncSession,
        organization_id: uuid.UUID,
        *,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.organization_id = organization_id
        self.settings = settings or get_settings()

    # ---------------------------------------------------------------- search

    async def search(
        self,
        *,
        embedding: Sequence[float],
        embedding_model: str,
        project_id: uuid.UUID,
        top_k: int | None = None,
        document_ids: Sequence[uuid.UUID] | None = None,
        max_distance: float | None = None,
    ) -> list[RetrievedChunk]:
        """Nearest chunks within one project.

        Raises :class:`EmptyCorpusError` when the project has nothing indexed
        and :class:`EmbeddingSpaceMismatchError` when what it does have was
        embedded by a different model. Both are distinct from "no chunk was
        close enough", which is an ordinary empty list: the caller renders
        those three outcomes very differently.
        """
        if len(embedding) != self.settings.embedding_dim:
            raise VectorStoreError(
                f"Query vector has {len(embedding)} dimensions, "
                f"expected {self.settings.embedding_dim}."
            )

        await self._verify_corpus(project_id=project_id, embedding_model=embedding_model)
        await self._apply_scan_settings()

        limit = top_k if top_k is not None else self.settings.retrieval_top_k
        # No fallback to a settings default: the caller knows which
        # embedder produced the query vector and therefore which scale the
        # distances are on. A silent default here would be the one global
        # number that cannot be right for both backends.
        threshold = max_distance

        distance = DocumentChunk.embedding.cosine_distance(embedding).label("distance")
        stmt = (
            select(DocumentChunk, Document.filename, distance)
            .join(Document, Document.id == DocumentChunk.document_id)
            # ---- the pre-filter -------------------------------------------
            # These predicates and the ORDER BY below belong to one statement.
            # The planner may satisfy them however it likes; what it may not
            # do is return a row from another organisation or project.
            .where(DocumentChunk.organization_id == self.organization_id)
            .where(DocumentChunk.project_id == project_id)
            .where(DocumentChunk.embedding_model == embedding_model)
            # A deleted document's chunks are removed at deletion time; this
            # guards the window where that has not happened yet, so an answer
            # can never cite a document the user has already removed.
            .where(Document.deleted_at.is_(None))
            .order_by(distance)
            .limit(limit)
        )
        if document_ids:
            stmt = stmt.where(DocumentChunk.document_id.in_(list(document_ids)))
        if threshold is not None:
            stmt = stmt.where(distance <= threshold)

        result = await self.session.execute(stmt)
        return [
            RetrievedChunk(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                document_filename=filename,
                chunk_index=chunk.chunk_index,
                text=chunk.text,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                pagination_fidelity=chunk.pagination_fidelity,
                embedding_model=chunk.embedding_model,
                distance=float(row_distance),
                sources=("vector",),
                score=float(row_distance),
            )
            for chunk, filename, row_distance in result.all()
        ]

    # ----------------------------------------------------------- corpus state

    async def corpus_models(self, project_id: uuid.UUID) -> set[str]:
        """Which embedders produced this project's chunks."""
        stmt = (
            select(DocumentChunk.embedding_model)
            .where(DocumentChunk.organization_id == self.organization_id)
            .where(DocumentChunk.project_id == project_id)
            .distinct()
        )
        result = await self.session.execute(stmt)
        return set(result.scalars().all())

    async def count(self, project_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(DocumentChunk)
            .where(DocumentChunk.organization_id == self.organization_id)
            .where(DocumentChunk.project_id == project_id)
        )
        result = await self.session.execute(stmt)
        return int(result.scalar_one())

    async def _verify_corpus(self, *, project_id: uuid.UUID, embedding_model: str) -> None:
        models = await self.corpus_models(project_id)
        if not models:
            raise EmptyCorpusError(
                "This project has no indexed content yet. Upload a document and "
                "wait for processing to finish before asking a question."
            )
        if embedding_model not in models:
            raise EmbeddingSpaceMismatchError(
                f"This project's content was embedded with "
                f"{', '.join(sorted(models))}, but the question was embedded "
                f"with {embedding_model}. Distances between the two are "
                "meaningless. Re-ingest the project's documents to search it "
                "with the current model."
            )
        # A corpus mid-re-embed legitimately holds two models at once. The
        # query's own model is present, the WHERE clause pins it, and the
        # stale half is simply not searched — so this is not an error.

    # ------------------------------------------------------- scan parameters

    async def _apply_scan_settings(self) -> None:
        """Tune the index scan for this transaction only.

        ``SET LOCAL`` so the values revert on commit and cannot leak onto the
        next checkout of a pooled connection. Neither value can be bound as a
        parameter, hence the validation: ``ef_search`` is forced through
        ``int`` and the scan mode is checked against a fixed set.
        """
        ef_search = max(1, int(self.settings.hnsw_ef_search))
        await self.session.execute(text(f"SET LOCAL hnsw.ef_search = {ef_search}"))

        mode = self.settings.hnsw_iterative_scan
        if mode not in _ITERATIVE_SCAN_MODES:
            raise VectorStoreError(
                f"HNSW_ITERATIVE_SCAN must be one of "
                f"{', '.join(sorted(_ITERATIVE_SCAN_MODES))}; got {mode!r}."
            )
        # Available from pgvector 0.8. On an older extension the GUC does not
        # exist and the SET fails; the filter still works, it just has worse
        # recall, so this must not take the whole query down with it.
        try:
            async with self.session.begin_nested():
                await self.session.execute(text(f"SET LOCAL hnsw.iterative_scan = {mode}"))
        except Exception as exc:  # noqa: BLE001 - older pgvector; degraded, not broken
            logger.warning(
                "hnsw_iterative_scan_unavailable",
                requested=mode,
                detail=str(exc)[:200],
            )
