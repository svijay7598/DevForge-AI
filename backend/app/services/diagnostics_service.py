"""Owner-only answers to "how does retrieval actually work here?".

Three questions, none of which the product could answer before:

1. *How is a document split?* -- the configured rule, and the chunks it
   actually produced, with the overlap measured from the stored text rather
   than quoted from the setting.
2. *What is the pipeline configured to do?* -- an allowlisted snapshot. See
   :mod:`app.schemas.diagnostics` for why it is an allowlist and not a dump.
3. *Why did it cite that?* -- a probe that runs retrieval and reports each
   arm's ranking, the weights applied and the fused arithmetic.

The probe calls :meth:`RetrievalExplainer.explain`, which is implemented by
the same object and the same code path the answer route uses. That is the
whole design: a diagnostic that reconstructs the thing it describes drifts
away from it silently, and the three throwaway scripts this replaces each
drifted within one phase of being written.

The probe **writes nothing** -- no conversation, no message, no usage row.
It is an inspection, not a product action. It does spend one real embedding
call, which is part of why it sits behind an owner-only permission.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import NotFoundError
from app.models.document import Document
from app.models.enums import PaginationFidelity, Permission, ProjectRole
from app.models.project import Project
from app.models.rag import DocumentChunk
from app.rag.chunking.splitter import BREAK_CANDIDATES, MAX_BREAK_LOOKBACK
from app.rag.embeddings.base import Embedder
from app.rag.retrieval.base import RetrievalExplainer, RetrievalTrace
from app.rag.retrieval.grading import content_terms
from app.repositories.document_repository import DocumentRepository
from app.repositories.project_repository import (
    ProjectMemberRepository,
    ProjectRepository,
)
from app.repositories.rag_repository import DocumentChunkRepository
from app.schemas.diagnostics import (
    ChunkingSnapshot,
    ChunkInspection,
    DocumentChunkInspection,
    EmbeddingSnapshot,
    PipelineSnapshot,
    ProbeArm,
    ProbeFusedHit,
    ProbeHit,
    ProbePass,
    RetrievalProbeResponse,
    RetrievalSnapshot,
    ValidationSnapshot,
)
from app.services.authorization import AuthContext

#: How much chunk text a probe hit carries. The probe is about *ranking*,
#: not about reading the corpus -- the chunk inspector is where full text
#: belongs, and it is scoped to one document the caller named.
SNIPPET_CHARS = 240

#: Ceiling on how much of two chunks is compared when measuring the observed
#: overlap. Comfortably above any sane ``chunk_overlap_chars``, and it keeps
#: the comparison linear in the setting rather than in document length.
MAX_OVERLAP_PROBE = 2000


class DiagnosticsService:
    """Reads how retrieval is configured and what it did. Never writes."""

    def __init__(
        self,
        session: AsyncSession,
        context: AuthContext,
        *,
        explainer: RetrievalExplainer,
        embedder: Embedder,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.context = context
        #: Asked what it *is* rather than trusting the setting that was
        #: meant to configure it: a backend that names its own model
        #: ignores ``EMBEDDING_MODEL`` entirely.
        self.embedder = embedder
        #: Injected behind a protocol for the same reason ``RagService``
        #: takes its retriever that way: this module must not import a
        #: retrieval implementation, or contract C3 ("services stay free of
        #: AI concerns") stops being true the moment the optional reranker
        #: is switched on.
        self.explainer = explainer
        self.settings = settings or get_settings()

        self.documents = DocumentRepository(session, context.organization_id)
        self.chunks = DocumentChunkRepository(session, context.organization_id)
        self.projects = ProjectRepository(session, context.organization_id)
        self.project_members = ProjectMemberRepository(session)

    # --------------------------------------------------------------- config

    def pipeline(self) -> PipelineSnapshot:
        """The configured pipeline. Allowlisted field by field."""
        self.context.require(Permission.RAG_INSPECT)
        settings = self.settings

        arms = ["vector", "keyword", "fuzzy"] if settings.retrieval_hybrid_enabled else ["vector"]
        return PipelineSnapshot(
            chunking=ChunkingSnapshot(
                size_chars=settings.chunk_size_chars,
                overlap_chars=settings.chunk_overlap_chars,
                min_chars=settings.chunk_min_chars,
                # Read from the splitter rather than restated here, so the
                # page cannot describe a rule the code stopped following.
                break_candidates=list(BREAK_CANDIDATES),
                max_break_lookback=MAX_BREAK_LOOKBACK,
                strategy="page-aware character windows",
            ),
            embedding=EmbeddingSnapshot(
                backend=settings.embedding_backend.value,
                # From the embedder, not the setting. See EmbeddingSnapshot.
                model=self.embedder.model_id,
                configured_model=settings.embedding_model,
                dimensions=self.embedder.dimension,
                batch_size=settings.embedding_batch_size,
                semantic=self.embedder.carries_semantics,
                max_distance=self.embedder.max_distance,
            ),
            retrieval=RetrievalSnapshot(
                hybrid_enabled=settings.retrieval_hybrid_enabled,
                arms=arms,
                top_k=settings.retrieval_top_k,
                candidate_multiplier=settings.retrieval_candidate_multiplier,
                fusion_k=settings.retrieval_fusion_k,
                fuzzy_min_similarity=settings.retrieval_fuzzy_min_similarity,
                vocabulary_min_similarity=settings.retrieval_vocabulary_min_similarity,
                max_attempts=settings.retrieval_max_attempts,
                routing_enabled=settings.retrieval_routing_enabled,
                lexical_arm_weight=settings.retrieval_lexical_arm_weight,
                llm_rerank=settings.retrieval_llm_rerank,
                max_distance=settings.retrieval_max_distance,
            ),
            validation=ValidationSnapshot(
                enabled=settings.citation_validation_enabled,
                llm_validation=settings.citation_llm_validation,
                min_overlap=settings.citation_support_min_overlap,
            ),
        )

    # --------------------------------------------------------------- chunks

    async def document_chunks(self, document_id: uuid.UUID) -> DocumentChunkInspection:
        """What the chunker actually produced for one document."""
        self.context.require(Permission.RAG_INSPECT)

        document = await self.documents.get(document_id)
        if document is None:
            raise NotFoundError(f"Document {document_id} was not found.")
        await self._require_project(document.project_id)

        rows = await self.chunks.list_for_document(document_id)
        return DocumentChunkInspection(
            document_id=document.id,
            filename=document.filename,
            pagination_fidelity=_fidelity(document),
            chunk_count=len(rows),
            configured_size_chars=self.settings.chunk_size_chars,
            configured_overlap_chars=self.settings.chunk_overlap_chars,
            chunks=_inspect(rows),
        )

    # ---------------------------------------------------------------- probe

    async def probe(self, *, project_id: uuid.UUID, question: str) -> RetrievalProbeResponse:
        """Run retrieval and report the working, without recording anything."""
        self.context.require(Permission.RAG_INSPECT)
        await self._require_project(project_id)

        explanation = await self.explainer.explain(project_id=project_id, question=question)
        outcome = explanation.outcome
        return RetrievalProbeResponse(
            question=question,
            query_class=outcome.query_class,
            strategy=outcome.strategy,
            attempts=outcome.attempts,
            grade=outcome.grade.value,
            grade_reason=outcome.reason,
            kept_query=outcome.query,
            passes=[_describe(trace) for trace in explanation.passes],
        )

    # ------------------------------------------------------------ internals

    async def _require_project(self, project_id: uuid.UUID) -> Project:
        """Project-level narrowing on top of the organisation permission.

        Redundant today -- an owner holds every permission and sees every
        project -- and kept anyway, because "the only caller is an owner" is
        a property of the current permission matrix rather than of this
        code, and the matrix is a dict somebody will edit.
        """
        project = await self.projects.get(project_id)
        if project is None:
            raise NotFoundError(f"Project {project_id} was not found.")
        member = await self.project_members.get_membership(
            project_id=project_id, user_id=self.context.user_id
        )
        role = ProjectRole(member.role) if member is not None else None
        self.context.require_project(Permission.RAG_INSPECT, role)
        return project


def _fidelity(document: Document) -> PaginationFidelity:
    value = document.pagination_fidelity
    return PaginationFidelity(value) if value else PaginationFidelity.APPROXIMATE


def _inspect(rows: Sequence[DocumentChunk]) -> list[ChunkInspection]:
    return [
        ChunkInspection(
            chunk_index=row.chunk_index,
            page_start=row.page_start,
            page_end=row.page_end,
            character_count=row.character_count,
            embedding_model=row.embedding_model,
            content_hash_prefix=row.content_hash[:12],
            text=row.text,
            overlap_with_previous=(
                _observed_overlap(rows[position - 1].text, row.text) if position else 0
            ),
        )
        for position, row in enumerate(rows)
    ]


def _observed_overlap(previous: str, current: str) -> int:
    """Characters the start of ``current`` shares with the end of ``previous``.

    Measured rather than assumed. The configured overlap is a *maximum*: the
    splitter prefers a real break point and will take one early, so the
    overlap a chunk actually carries is usually smaller than the setting.
    Showing the setting where the measurement belongs would misreport the
    one thing this view exists to reveal.
    """
    span = min(len(previous), len(current), MAX_OVERLAP_PROBE)
    for size in range(span, 0, -1):
        if previous[-size:] == current[:size]:
            return size
    return 0


def _describe(trace: RetrievalTrace) -> ProbePass:
    return ProbePass(
        query=trace.query,
        arms=[
            ProbeArm(
                arm=name,
                abstained=not hits,
                hits=[
                    ProbeHit(
                        rank=hit.rank,
                        chunk_index=hit.chunk.chunk_index,
                        document_id=hit.chunk.document_id,
                        document_filename=hit.chunk.document_filename,
                        page_start=hit.chunk.page_start,
                        page_end=hit.chunk.page_end,
                        distance=hit.chunk.distance,
                        score=hit.chunk.score,
                        snippet=_snippet(hit.chunk.text, trace.query),
                    )
                    for hit in hits
                ],
            )
            for name, hits in trace.arms.items()
        ],
        weights=dict(trace.weights),
        fused=[
            ProbeFusedHit(
                rank=hit.rank,
                chunk_index=hit.chunk.chunk_index,
                document_id=hit.chunk.document_id,
                document_filename=hit.chunk.document_filename,
                fused_score=hit.fused_score,
                ranks=dict(hit.ranks),
                snippet=_snippet(hit.chunk.text, trace.query),
            )
            for hit in trace.fused
        ],
    )


def _snippet(text: str, query: str = "") -> str:
    """A readable extract, centred on why this chunk matched.

    The head of the chunk is the wrong thing to show. Measured on the
    payments SRS: the chunk that matches *"What does REQ-010 say?"* contains
    ``REQ-010`` at character **550**, so a 240-character head snippet omits
    the one term the reader is looking for and makes a correct result read
    like a wrong one. I made exactly that misreading while driving this page
    for the first time, which is as good a demonstration as any.

    So the window is centred on the first query term the chunk actually
    contains, and falls back to the head when there is no query or no match
    -- the honest answer when nothing in the question appears in the text.
    """
    collapsed = " ".join(text.split())
    if len(collapsed) <= SNIPPET_CHARS:
        return collapsed

    start = _match_offset(collapsed, query)
    if start <= 0:
        return collapsed[:SNIPPET_CHARS].rstrip() + "…"

    # Centre the window, then pull back to a word boundary so the extract
    # does not begin mid-word.
    begin = max(0, start - SNIPPET_CHARS // 3)
    space = collapsed.find(" ", begin)
    if 0 <= space < begin + 20:
        begin = space + 1
    end = begin + SNIPPET_CHARS
    return (
        ("…" if begin else "")
        + collapsed[begin:end].rstrip()
        + ("…" if end < len(collapsed) else "")
    )


def _match_offset(text: str, query: str) -> int:
    """Where the first content term of ``query`` appears, or -1."""
    haystack = text.lower()
    for term in content_terms(query):
        found = haystack.find(term)
        if found >= 0:
            return found
    return -1
