"""The retrieval loop.

::

    retrieve (vector ∥ keyword ∥ fuzzy) → fuse by rank → grade
        ├─ sufficient         → answer
        ├─ weak, tries left   → reformulate → retrieve again → keep the better
        └─ insufficient       → refuse, with a reason

Three things about this are deliberate and easy to get wrong.

**The arms run in sequence, not concurrently.** They are three independent
round trips and the obvious instinct is to overlap them, but they share one
request-scoped ``AsyncSession`` and SQLAlchemy forbids that. See the comment
in :meth:`HybridRetriever._search` for why the few milliseconds are not worth
what buying them would cost.

**The second attempt has to be allowed to lose.** A reformulated query is a
guess. It is usually better -- that is why it is tried -- but "usually" is
not "always", and a loop that blindly keeps the last result it computed will
sometimes replace a good set with a worse one. The grade decides, and a tie
goes to the original: the user's own words win unless beating them is
demonstrable.

**A failing arm must not fail the question.** The vector arm can raise if the
corpus was embedded by a different model; that is a real error the user has
to see. The lexical arms failing is different -- the question can still be
answered semantically -- so they are allowed to return nothing and are logged
rather than raised.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.rag.embeddings.base import Embedder
from app.rag.retrieval.base import (
    ArmHit,
    FusedHit,
    GradedRetrieval,
    QueryReformulator,
    Reranker,
    RetrievalExplanation,
    RetrievalGrade,
    RetrievalGrader,
    RetrievalOutcome,
    RetrievalTrace,
)
from app.rag.retrieval.classify import QueryClass, arm_weights, classify_query
from app.rag.retrieval.fusion import reciprocal_rank_fusion
from app.vectorstore.lexical import PgLexicalStore
from app.vectorstore.pgvector import (
    EmptyCorpusError,
    PgVectorStore,
    RetrievedChunk,
)

logger = get_logger(__name__)


def _ranked(chunks: list[RetrievedChunk]) -> list[ArmHit]:
    """An arm's own result list, numbered from 1."""
    return [ArmHit(rank=position, chunk=chunk) for position, chunk in enumerate(chunks, start=1)]


#: Grades ordered worst to best, so two attempts can be compared.
_RANKING = {
    RetrievalGrade.INSUFFICIENT: 0,
    RetrievalGrade.WEAK: 1,
    RetrievalGrade.SUFFICIENT: 2,
}


class HybridRetriever:
    """Runs the arms, fuses them, grades the result, and retries once."""

    def __init__(
        self,
        *,
        vectors: PgVectorStore,
        lexical: PgLexicalStore,
        embedder: Embedder,
        grader: RetrievalGrader,
        reformulator: QueryReformulator | None = None,
        reranker: Reranker | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.vectors = vectors
        self.lexical = lexical
        self.embedder = embedder
        self.grader = grader
        self.reformulator = reformulator
        self.reranker = reranker
        self.settings = settings or get_settings()

    async def retrieve(
        self,
        *,
        project_id: uuid.UUID,
        question: str,
        document_ids: Sequence[uuid.UUID] | None = None,
        top_k: int | None = None,
    ) -> RetrievalOutcome:
        explanation = await self._run(
            project_id=project_id,
            question=question,
            document_ids=document_ids,
            top_k=top_k,
        )
        return explanation.outcome

    async def explain(
        self,
        *,
        project_id: uuid.UUID,
        question: str,
        document_ids: Sequence[uuid.UUID] | None = None,
        top_k: int | None = None,
    ) -> RetrievalExplanation:
        """The same retrieval, with the per-arm working kept.

        Calls exactly what :meth:`retrieve` calls -- not a reconstruction of
        it. A diagnostic that re-implements the thing it describes starts
        lying the first time the original changes, and the scripts this
        replaced did precisely that three times over.
        """
        return await self._run(
            project_id=project_id,
            question=question,
            document_ids=document_ids,
            top_k=top_k,
        )

    async def _run(
        self,
        *,
        project_id: uuid.UUID,
        question: str,
        document_ids: Sequence[uuid.UUID] | None = None,
        top_k: int | None = None,
    ) -> RetrievalExplanation:
        limit = top_k if top_k is not None else self.settings.retrieval_top_k
        attempts = max(1, self.settings.retrieval_max_attempts)

        # Classified from the question the user typed, once, and reused for
        # the reformulated attempt too. Re-classifying the rewrite would let
        # a repair that drops an identifier silently change how the second
        # attempt is ranked, which is not something the user asked for.
        query_class = classify_query(question) if self.settings.retrieval_routing_enabled else None

        passes: list[RetrievalTrace] = []

        chunks, trace = await self._search(
            project_id=project_id,
            query=question,
            document_ids=document_ids,
            top_k=limit,
            query_class=query_class,
        )
        passes.append(trace)
        graded = self.grader.grade(question=question, chunks=chunks)

        best: tuple[list[RetrievedChunk], GradedRetrieval, str] = (chunks, graded, question)
        used_attempts = 1

        if graded.grade is not RetrievalGrade.SUFFICIENT and attempts > 1:
            retried = await self._retry(
                project_id=project_id,
                question=question,
                document_ids=document_ids,
                top_k=limit,
                baseline=best,
                query_class=query_class,
                passes=passes,
            )
            if retried is not None:
                best, used_attempts = retried, 2

        chunks, graded, query = best
        if self.reranker is not None and chunks:
            chunks = await self.reranker.rerank(question=query, chunks=chunks, top_k=limit)

        return RetrievalExplanation(
            outcome=RetrievalOutcome(
                chunks=chunks,
                grade=graded.grade,
                reason=graded.reason,
                query=query,
                original_query=question if query != question else None,
                attempts=used_attempts,
                strategy=self._strategy(query_class),
                query_class=query_class.value if query_class is not None else None,
            ),
            passes=passes,
        )

    # ------------------------------------------------------------- internals

    async def _retry(
        self,
        *,
        project_id: uuid.UUID,
        question: str,
        document_ids: Sequence[uuid.UUID] | None,
        top_k: int,
        baseline: tuple[list[RetrievedChunk], GradedRetrieval, str],
        query_class: QueryClass | None,
        passes: list[RetrievalTrace],
    ) -> tuple[list[RetrievedChunk], GradedRetrieval, str] | None:
        """One reformulated attempt, kept only if it grades better."""
        if self.reformulator is None:
            return None

        rewritten = await self.reformulator.reformulate(project_id=project_id, question=question)
        if not rewritten:
            return None

        chunks, trace = await self._search(
            project_id=project_id,
            query=rewritten,
            document_ids=document_ids,
            top_k=top_k,
            query_class=query_class,
        )
        # Recorded before the grade decides anything. A second pass that
        # loses is exactly the one a reader wants to see, and dropping it
        # would make the retry look like it never happened.
        passes.append(trace)
        graded = self.grader.grade(question=rewritten, chunks=chunks)

        _, baseline_grade, _ = baseline
        improved = _RANKING[graded.grade] > _RANKING[baseline_grade.grade]
        logger.info(
            "retrieval_reformulated",
            project_id=str(project_id),
            before=baseline_grade.grade.value,
            after=graded.grade.value,
            kept=improved,
        )
        # A tie keeps the user's own wording. The rewrite has to earn it.
        return (chunks, graded, rewritten) if improved else None

    async def _search(
        self,
        *,
        project_id: uuid.UUID,
        query: str,
        document_ids: Sequence[uuid.UUID] | None,
        top_k: int,
        query_class: QueryClass | None = None,
    ) -> tuple[list[RetrievedChunk], RetrievalTrace]:
        if not self.settings.retrieval_hybrid_enabled:
            vector_only = await self._vector(
                project_id=project_id, query=query, document_ids=document_ids, top_k=top_k
            )
            # ``fused`` stays empty rather than being filled in with the
            # vector order. No fusion ran, and a trace that implies it did
            # would misreport the one setting the reader is looking at.
            return vector_only, RetrievalTrace(
                query=query,
                arms={"vector": _ranked(vector_only)},
                weights={},
                fused=[],
            )

        # Sequential, not concurrent. The obvious next thought is "these are
        # three independent round trips, run them in parallel" -- and it is
        # wrong here: all three share one request-scoped AsyncSession, and a
        # SQLAlchemy session cannot be used from two tasks at once. Giving
        # each arm its own connection would break the single transaction the
        # rest of the request relies on, to save a few milliseconds on three
        # indexed lookups.
        vector = await self._vector(
            project_id=project_id, query=query, document_ids=document_ids, top_k=top_k
        )
        keyword = await self._safely(
            "keyword",
            self.lexical.search_fulltext(
                query=query, project_id=project_id, top_k=top_k, document_ids=document_ids
            ),
        )
        fuzzy = await self._safely(
            "fuzzy",
            self.lexical.search_fuzzy(
                query=query, project_id=project_id, top_k=top_k, document_ids=document_ids
            ),
        )

        arms = {"vector": vector, "keyword": keyword, "fuzzy": fuzzy}
        weights = (
            arm_weights(query_class, lexical_weight=self.settings.retrieval_lexical_arm_weight)
            if query_class is not None
            else {}
        )
        fused = reciprocal_rank_fusion(
            arms,
            k=self.settings.retrieval_fusion_k,
            limit=top_k,
            weights=weights or None,
        )
        trace = RetrievalTrace(
            query=query,
            arms={name: _ranked(hits) for name, hits in arms.items()},
            weights=dict(weights),
            fused=[
                FusedHit(
                    rank=position,
                    chunk=candidate.chunk,
                    fused_score=candidate.fused_score,
                    ranks=dict(candidate.ranks),
                )
                for position, candidate in enumerate(fused, start=1)
            ],
        )
        return [candidate.chunk for candidate in fused], trace

    async def _vector(
        self,
        *,
        project_id: uuid.UUID,
        query: str,
        document_ids: Sequence[uuid.UUID] | None,
        top_k: int,
    ) -> list[RetrievedChunk]:
        """The semantic arm. Its failures are the caller's problem.

        An embedding-space mismatch or a missing model is a configuration
        error the user must be told about, so unlike the lexical arms this
        one is not wrapped -- except for an empty corpus, which is an
        ordinary state and not an error.
        """
        vector = await self.embedder.embed_query(query)
        threshold = (
            self.settings.retrieval_max_distance
            if self.settings.retrieval_max_distance is not None
            else self.embedder.max_distance
        )
        try:
            return await self.vectors.search(
                embedding=vector,
                embedding_model=self.embedder.model_id,
                project_id=project_id,
                top_k=top_k,
                document_ids=document_ids,
                max_distance=threshold,
            )
        except EmptyCorpusError:
            return []

    async def _safely(self, arm: str, coro) -> list[RetrievedChunk]:  # type: ignore[no-untyped-def]
        """Run a lexical arm, letting it fail without failing the question."""
        try:
            return await coro
        except Exception as exc:  # noqa: BLE001 - deliberate: see docstring
            # Swallowed on purpose. The semantic arm can still answer, and
            # degrading to Phase 4 behaviour beats a 500 on a question the
            # vector index would have handled. Logged at warning so it is
            # not invisible.
            logger.warning("retrieval_arm_failed", arm=arm, error=str(exc))
            return []

    def _strategy(self, query_class: QueryClass | None = None) -> str:
        if not self.settings.retrieval_hybrid_enabled:
            return "vector"
        strategy = "hybrid-rrf+llm" if self.reranker is not None else "hybrid-rrf"
        if query_class is QueryClass.LEXICAL:
            # Named only when routing actually changed the weighting. A
            # conceptual question ranks exactly as it did in Phase 5a, and
            # labelling it would imply something happened that did not.
            strategy += "+lexical"
        return strategy
