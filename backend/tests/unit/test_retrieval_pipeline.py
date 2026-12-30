"""The retrieval loop: arms, fusion, grading, and the bounded retry.

The behaviour worth protecting here is the one that is easy to get subtly
wrong: **a reformulated attempt is allowed to lose**. Rewriting a query is a
guess, usually a good one, and a loop that keeps whatever it computed last
will sometimes replace a good result set with a worse one. The grade decides,
and a tie goes to the words the user actually typed.

The fakes below resolve the vector arm *through the embedder*, because that
is how the real pipeline works -- ``PgVectorStore.search`` never sees a query
string, only the vector one was turned into. A fake that keyed off a query
string directly would quietly stop telling the two attempts apart.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import pytest

from app.core.config import Settings
from app.rag.embeddings.base import EmbeddingError
from app.rag.retrieval.base import GradedRetrieval, RetrievalGrade
from app.rag.retrieval.pipeline import HybridRetriever
from app.vectorstore.pgvector import EmptyCorpusError, RetrievedChunk

PROJECT = uuid.UUID(int=7)


def chunk(n: int, *, distance: float | None = 0.3) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.UUID(int=n),
        document_id=uuid.UUID(int=1),
        document_filename="srs.pdf",
        chunk_index=n,
        text=f"passage {n}",
        page_start=1,
        page_end=1,
        pagination_fidelity="exact",
        embedding_model="fake:v1",
        distance=distance,
        sources=("vector",),
    )


class FakeEmbedder:
    """Encodes each distinct query as a vector the fake store can decode."""

    model_id = "fake:v1"
    dimension = 8
    carries_semantics = True
    max_distance = 0.7

    def __init__(self, *, fail: Exception | None = None) -> None:
        self.fail = fail
        self.queries: list[str] = []

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [[0.0] * 8 for _ in texts]

    async def embed_query(self, text: str) -> list[float]:
        if self.fail is not None:
            raise self.fail
        self.queries.append(text)
        return [float(len(self.queries))] * 8

    def query_for(self, embedding: Sequence[float]) -> str:
        return self.queries[int(embedding[0]) - 1]


class FakeVectors:
    def __init__(
        self,
        embedder: FakeEmbedder,
        by_query: dict[str, list[RetrievedChunk]],
        *,
        error: Exception | None = None,
    ) -> None:
        self.embedder = embedder
        self.by_query = by_query
        self.error = error
        self.calls: list[str] = []

    async def search(self, *, embedding: Sequence[float], **_: object) -> list[RetrievedChunk]:
        if self.error is not None:
            raise self.error
        query = self.embedder.query_for(embedding)
        self.calls.append(query)
        return list(self.by_query.get(query, []))


class FakeLexical:
    def __init__(
        self,
        fulltext: dict[str, list[RetrievedChunk]] | None = None,
        fuzzy: dict[str, list[RetrievedChunk]] | None = None,
        *,
        fulltext_error: Exception | None = None,
    ) -> None:
        self.fulltext = fulltext or {}
        self.fuzzy = fuzzy or {}
        self.fulltext_error = fulltext_error
        self.calls: list[str] = []

    async def search_fulltext(self, *, query: str, **_: object) -> list[RetrievedChunk]:
        self.calls.append(f"keyword:{query}")
        if self.fulltext_error is not None:
            raise self.fulltext_error
        return list(self.fulltext.get(query, []))

    async def search_fuzzy(self, *, query: str, **_: object) -> list[RetrievedChunk]:
        self.calls.append(f"fuzzy:{query}")
        return list(self.fuzzy.get(query, []))


class ScriptedGrader:
    """Grades by query string, so a retry can be made better or worse."""

    def __init__(self, grades: dict[str, RetrievalGrade]) -> None:
        self.grades = grades
        self.seen: list[str] = []

    def grade(self, *, question: str, chunks: Sequence[RetrievedChunk]) -> GradedRetrieval:
        self.seen.append(question)
        grade = self.grades.get(question, RetrievalGrade.SUFFICIENT)
        return GradedRetrieval(grade, f"graded {grade.value}")


class ScriptedReformulator:
    def __init__(self, rewrite: str | None) -> None:
        self.rewrite = rewrite
        self.calls = 0

    async def reformulate(self, *, project_id: uuid.UUID, question: str) -> str | None:
        self.calls += 1
        return self.rewrite


class ReverseReranker:
    """Stands in for the opt-in LLM reranker without calling a model."""

    def __init__(self) -> None:
        self.calls = 0
        self.questions: list[str] = []

    async def rerank(
        self, *, question: str, chunks: Sequence[RetrievedChunk], top_k: int
    ) -> list[RetrievedChunk]:
        self.calls += 1
        self.questions.append(question)
        return list(reversed(list(chunks)))


def build(
    *,
    vector_hits: dict[str, list[RetrievedChunk]] | None = None,
    lexical: FakeLexical | None = None,
    grades: dict[str, RetrievalGrade] | None = None,
    reformulator: ScriptedReformulator | None = None,
    reranker: ReverseReranker | None = None,
    embedder: FakeEmbedder | None = None,
    vector_error: Exception | None = None,
    **overrides: object,
) -> tuple[HybridRetriever, FakeVectors]:
    embedder = embedder or FakeEmbedder()
    vectors = FakeVectors(embedder, vector_hits or {}, error=vector_error)
    settings = Settings(_env_file=None, **overrides)  # type: ignore[arg-type]
    pipeline = HybridRetriever(
        vectors=vectors,  # type: ignore[arg-type]
        lexical=lexical or FakeLexical(),  # type: ignore[arg-type]
        embedder=embedder,  # type: ignore[arg-type]
        grader=ScriptedGrader(grades or {}),  # type: ignore[arg-type]
        reformulator=reformulator,  # type: ignore[arg-type]
        reranker=reranker,  # type: ignore[arg-type]
        settings=settings,
    )
    return pipeline, vectors


class TestArms:
    async def test_all_three_arms_run_and_are_fused(self) -> None:
        lexical = FakeLexical(
            fulltext={"refund window": [chunk(2)]},
            fuzzy={"refund window": [chunk(3)]},
        )
        pipeline, _ = build(vector_hits={"refund window": [chunk(1)]}, lexical=lexical)

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert lexical.calls == ["keyword:refund window", "fuzzy:refund window"]
        assert {c.chunk_index for c in outcome.chunks} == {1, 2, 3}
        assert outcome.strategy == "hybrid-rrf"

    async def test_disabling_hybrid_falls_back_to_phase_four_exactly(self) -> None:
        lexical = FakeLexical(fulltext={"refund window": [chunk(2)]})
        pipeline, _ = build(
            vector_hits={"refund window": [chunk(1)]},
            lexical=lexical,
            retrieval_hybrid_enabled=False,
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert lexical.calls == []
        assert [c.chunk_index for c in outcome.chunks] == [1]
        assert outcome.strategy == "vector"

    async def test_a_failing_lexical_arm_does_not_fail_the_question(self) -> None:
        """The semantic arm can still answer. A 500 here would be a
        regression from Phase 4 on a question it used to handle."""
        pipeline, _ = build(
            vector_hits={"refund window": [chunk(1)]},
            lexical=FakeLexical(fulltext_error=RuntimeError("index missing")),
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert [c.chunk_index for c in outcome.chunks] == [1]

    async def test_an_embedding_failure_is_not_swallowed(self) -> None:
        """A deployment pointed at a model it cannot load must say so."""
        pipeline, _ = build(embedder=FakeEmbedder(fail=EmbeddingError("no model")))

        with pytest.raises(EmbeddingError):
            await pipeline.retrieve(project_id=PROJECT, question="refund window")

    async def test_an_empty_corpus_is_a_state_not_an_error(self) -> None:
        lexical = FakeLexical(fulltext={"refund window": [chunk(2)]})
        pipeline, _ = build(
            lexical=lexical,
            vector_error=EmptyCorpusError("nothing indexed"),
            grades={"refund window": RetrievalGrade.WEAK},
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert [c.chunk_index for c in outcome.chunks] == [2]


class TestRetryLoop:
    async def test_a_sufficient_first_attempt_is_not_retried(self) -> None:
        reformulator = ScriptedReformulator("something else")
        pipeline, vectors = build(
            vector_hits={"refund window": [chunk(1)]},
            grades={"refund window": RetrievalGrade.SUFFICIENT},
            reformulator=reformulator,
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert reformulator.calls == 0
        assert vectors.calls == ["refund window"]
        assert outcome.attempts == 1
        assert outcome.reformulated is False

    async def test_a_weak_attempt_is_retried_and_a_better_one_is_kept(self) -> None:
        """The typo case: the rewrite finds what the original could not."""
        pipeline, vectors = build(
            vector_hits={"sytem requirements": [], "system requirements": [chunk(2)]},
            grades={
                "sytem requirements": RetrievalGrade.WEAK,
                "system requirements": RetrievalGrade.SUFFICIENT,
            },
            reformulator=ScriptedReformulator("system requirements"),
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="sytem requirements")

        assert vectors.calls == ["sytem requirements", "system requirements"]
        assert outcome.query == "system requirements"
        assert outcome.original_query == "sytem requirements"
        assert outcome.reformulated is True
        assert outcome.attempts == 2
        assert [c.chunk_index for c in outcome.chunks] == [2]

    async def test_a_retry_that_grades_worse_is_discarded(self) -> None:
        """The user's own wording wins unless beating it is demonstrable."""
        pipeline, _ = build(
            vector_hits={"refund window": [chunk(1)], "refunds": [chunk(9)]},
            grades={
                "refund window": RetrievalGrade.WEAK,
                "refunds": RetrievalGrade.INSUFFICIENT,
            },
            reformulator=ScriptedReformulator("refunds"),
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert outcome.query == "refund window"
        assert outcome.reformulated is False
        assert outcome.attempts == 1
        assert outcome.grade is RetrievalGrade.WEAK
        assert [c.chunk_index for c in outcome.chunks] == [1]

    async def test_a_tie_keeps_the_original_question(self) -> None:
        pipeline, _ = build(
            vector_hits={"refund window": [chunk(1)], "refunds": [chunk(9)]},
            grades={
                "refund window": RetrievalGrade.WEAK,
                "refunds": RetrievalGrade.WEAK,
            },
            reformulator=ScriptedReformulator("refunds"),
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert outcome.query == "refund window"
        assert outcome.reformulated is False
        assert [c.chunk_index for c in outcome.chunks] == [1]

    async def test_a_reformulator_with_nothing_to_offer_costs_no_search(self) -> None:
        pipeline, vectors = build(
            vector_hits={"refund window": [chunk(1)]},
            grades={"refund window": RetrievalGrade.WEAK},
            reformulator=ScriptedReformulator(None),
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert vectors.calls == ["refund window"]
        assert outcome.attempts == 1

    async def test_without_a_reformulator_there_is_no_second_attempt(self) -> None:
        pipeline, vectors = build(
            vector_hits={"refund window": [chunk(1)]},
            grades={"refund window": RetrievalGrade.INSUFFICIENT},
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert vectors.calls == ["refund window"]
        assert outcome.attempts == 1

    async def test_the_attempt_budget_is_respected(self) -> None:
        pipeline, vectors = build(
            vector_hits={"refund window": [chunk(1)], "refunds": [chunk(9)]},
            grades={
                "refund window": RetrievalGrade.WEAK,
                "refunds": RetrievalGrade.SUFFICIENT,
            },
            reformulator=ScriptedReformulator("refunds"),
            retrieval_max_attempts=1,
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert vectors.calls == ["refund window"]
        assert outcome.attempts == 1


class TestReranker:
    async def test_the_reranker_is_absent_from_the_default_path(self) -> None:
        """Phase 5a's promise: no model call unless one is opted into."""
        pipeline, _ = build(vector_hits={"refund window": [chunk(1)]})

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert outcome.strategy == "hybrid-rrf"

    async def test_an_opted_in_reranker_reorders_and_is_named(self) -> None:
        reranker = ReverseReranker()
        pipeline, _ = build(vector_hits={"refund window": [chunk(1), chunk(2)]}, reranker=reranker)

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert reranker.calls == 1
        assert [c.chunk_index for c in outcome.chunks] == [2, 1]
        assert outcome.strategy == "hybrid-rrf+llm"

    async def test_the_reranker_is_not_asked_about_an_empty_set(self) -> None:
        reranker = ReverseReranker()
        pipeline, _ = build(
            grades={"refund window": RetrievalGrade.INSUFFICIENT}, reranker=reranker
        )

        await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert reranker.calls == 0

    async def test_the_reranker_sees_the_query_that_actually_ran(self) -> None:
        """After a kept reformulation, reranking against the user's original
        wording would judge passages by a query they never matched."""
        reranker = ReverseReranker()
        pipeline, _ = build(
            vector_hits={"sytem requirements": [], "system requirements": [chunk(2)]},
            grades={
                "sytem requirements": RetrievalGrade.WEAK,
                "system requirements": RetrievalGrade.SUFFICIENT,
            },
            reformulator=ScriptedReformulator("system requirements"),
            reranker=reranker,
        )

        await pipeline.retrieve(project_id=PROJECT, question="sytem requirements")

        assert reranker.questions == ["system requirements"]


class TestOutcome:
    async def test_a_weak_result_is_still_answerable(self) -> None:
        """Refusing on WEAK would throw away correct answers to awkward
        questions. The generator gets the passages and may still decline."""
        pipeline, _ = build(
            vector_hits={"refund window": [chunk(1)]},
            grades={"refund window": RetrievalGrade.WEAK},
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert outcome.grade is RetrievalGrade.WEAK
        assert outcome.answerable is True

    async def test_an_insufficient_result_is_not_answerable(self) -> None:
        pipeline, _ = build(
            vector_hits={"refund window": [chunk(1)]},
            grades={"refund window": RetrievalGrade.INSUFFICIENT},
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert outcome.answerable is False

    async def test_an_empty_result_is_never_answerable(self) -> None:
        pipeline, _ = build(grades={"refund window": RetrievalGrade.SUFFICIENT})

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert outcome.chunks == []
        assert outcome.answerable is False

    async def test_the_reason_is_carried_for_the_user_to_read(self) -> None:
        """ "Insufficient evidence" with no explanation is the Phase 4
        complaint this phase exists to answer."""
        pipeline, _ = build(grades={"refund window": RetrievalGrade.INSUFFICIENT})

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert outcome.reason == "graded insufficient"

    async def test_top_k_overrides_the_configured_default(self) -> None:
        pipeline, _ = build(vector_hits={"refund window": [chunk(n) for n in range(1, 6)]})

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window", top_k=2)

        assert len(outcome.chunks) == 2


class TestRouting:
    async def test_an_identifier_question_is_classified_and_named(self) -> None:
        pipeline, _ = build(vector_hits={"What does REQ-010 say?": [chunk(1)]})

        outcome = await pipeline.retrieve(project_id=PROJECT, question="What does REQ-010 say?")

        assert outcome.query_class == "lexical"
        assert outcome.strategy == "hybrid-rrf+lexical"

    async def test_an_ordinary_question_is_not_relabelled(self) -> None:
        """A conceptual question ranks exactly as it did in Phase 5a, so
        saying "+lexical" would imply something happened that did not."""
        pipeline, _ = build(vector_hits={"refund window": [chunk(1)]})

        outcome = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        assert outcome.query_class == "conceptual"
        assert outcome.strategy == "hybrid-rrf"

    async def test_disabling_routing_decides_no_class_at_all(self) -> None:
        """None, not "conceptual". Never having classified is different
        from having classified and found nothing special."""
        pipeline, _ = build(
            vector_hits={"What does REQ-010 say?": [chunk(1)]},
            retrieval_routing_enabled=False,
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="What does REQ-010 say?")

        assert outcome.query_class is None
        assert outcome.strategy == "hybrid-rrf"

    async def test_the_keyword_arm_outranks_the_vector_arm_on_an_identifier(self) -> None:
        """The ADR-0013 defect, end to end through the pipeline.

        The arms disagree symmetrically: each ranks a different chunk first
        and the other third. Unweighted that is an exact tie settled by
        chunk UUID; routing settles it on evidence.
        """
        question = "What does REQ-010 say?"
        lexical = FakeLexical(
            fulltext={question: [chunk(1), chunk(2), chunk(3)]},
        )
        pipeline, _ = build(vector_hits={question: [chunk(3), chunk(4), chunk(1)]}, lexical=lexical)

        outcome = await pipeline.retrieve(project_id=PROJECT, question=question)

        assert outcome.chunks[0].chunk_index == 1

    async def test_routing_survives_a_reformulated_retry(self) -> None:
        """The class is decided from what the user typed and reused.

        Re-classifying the rewrite would let a repair that drops the
        identifier silently change how the second attempt is ranked.
        """
        pipeline, _ = build(
            vector_hits={"REQ-010 wrdos": [], "REQ-010 words": [chunk(2)]},
            grades={
                "REQ-010 wrdos": RetrievalGrade.WEAK,
                "REQ-010 words": RetrievalGrade.SUFFICIENT,
            },
            reformulator=ScriptedReformulator("REQ-010 words"),
        )

        outcome = await pipeline.retrieve(project_id=PROJECT, question="REQ-010 wrdos")

        assert outcome.attempts == 2
        assert outcome.query_class == "lexical"
        assert outcome.strategy == "hybrid-rrf+lexical"


class TestTrace:
    """The diagnostics probe reports what retrieval did, not a reconstruction.

    The point of every test here is fidelity. A trace that *looks* right but
    was assembled separately from the fused result would answer "why did it
    cite that?" with a plausible lie, and the throwaway scripts this feature
    replaced did exactly that.
    """

    async def test_explain_returns_the_same_outcome_as_retrieve(self) -> None:
        """Same inputs, same answer. The probe adds working, not behaviour."""
        lexical = FakeLexical(
            fulltext={"refund window": [chunk(2)]},
            fuzzy={"refund window": [chunk(3)]},
        )
        pipeline, _ = build(vector_hits={"refund window": [chunk(1)]}, lexical=lexical)
        plain = await pipeline.retrieve(project_id=PROJECT, question="refund window")

        lexical2 = FakeLexical(
            fulltext={"refund window": [chunk(2)]},
            fuzzy={"refund window": [chunk(3)]},
        )
        pipeline2, _ = build(vector_hits={"refund window": [chunk(1)]}, lexical=lexical2)
        explained = await pipeline2.explain(project_id=PROJECT, question="refund window")

        assert explained.outcome.strategy == plain.strategy
        assert explained.outcome.grade == plain.grade
        assert [c.chunk_index for c in explained.outcome.chunks] == [
            c.chunk_index for c in plain.chunks
        ]

    async def test_the_trace_records_each_arm_separately(self) -> None:
        lexical = FakeLexical(
            fulltext={"refund window": [chunk(2)]},
            fuzzy={"refund window": [chunk(3)]},
        )
        pipeline, _ = build(vector_hits={"refund window": [chunk(1)]}, lexical=lexical)

        explanation = await pipeline.explain(project_id=PROJECT, question="refund window")

        [trace] = explanation.passes
        assert [h.chunk.chunk_index for h in trace.arms["vector"]] == [1]
        assert [h.chunk.chunk_index for h in trace.arms["keyword"]] == [2]
        assert [h.chunk.chunk_index for h in trace.arms["fuzzy"]] == [3]
        assert [h.rank for h in trace.arms["vector"]] == [1]

    async def test_an_arm_that_abstained_is_present_and_empty(self) -> None:
        """Absent and empty mean different things to a reader.

        An arm that returned nothing is evidence; an arm that never ran is a
        configuration fact. Collapsing them would hide which one happened.
        """
        pipeline, _ = build(vector_hits={"refund window": [chunk(1)]})

        explanation = await pipeline.explain(project_id=PROJECT, question="refund window")

        [trace] = explanation.passes
        assert trace.arms["keyword"] == []
        assert trace.arms["fuzzy"] == []

    async def test_the_fused_list_carries_the_arithmetic(self) -> None:
        lexical = FakeLexical(fulltext={"refund window": [chunk(2), chunk(1)]})
        pipeline, _ = build(vector_hits={"refund window": [chunk(1)]}, lexical=lexical)

        explanation = await pipeline.explain(project_id=PROJECT, question="refund window")

        [trace] = explanation.passes
        top = trace.fused[0]
        # Found by both arms, so both ranks are recorded and the score is
        # their sum -- the number a reader needs to see to believe the order.
        assert top.chunk.chunk_index == 1
        assert top.ranks == {"vector": 1, "keyword": 2}
        assert top.fused_score == pytest.approx(1 / 61 + 1 / 62)

    async def test_the_trace_matches_the_order_actually_returned(self) -> None:
        """The claim that makes the probe trustworthy."""
        lexical = FakeLexical(fulltext={"q": [chunk(3), chunk(2)]})
        pipeline, _ = build(vector_hits={"q": [chunk(2), chunk(1)]}, lexical=lexical)

        explanation = await pipeline.explain(project_id=PROJECT, question="q")

        [trace] = explanation.passes
        assert [h.chunk.chunk_index for h in trace.fused] == [
            c.chunk_index for c in explanation.outcome.chunks
        ]

    async def test_routing_weights_appear_in_the_trace(self) -> None:
        question = "What does REQ-010 say?"
        lexical = FakeLexical(fulltext={question: [chunk(1)]})
        pipeline, _ = build(vector_hits={question: [chunk(2)]}, lexical=lexical)

        explanation = await pipeline.explain(project_id=PROJECT, question=question)

        [trace] = explanation.passes
        assert trace.weights == {"keyword": 1.5}

    async def test_a_conceptual_question_records_no_weights(self) -> None:
        """Empty, not ``{"keyword": 1.0}``. Nothing was weighted."""
        pipeline, _ = build(vector_hits={"how are refunds handled": [chunk(1)]})

        explanation = await pipeline.explain(project_id=PROJECT, question="how are refunds handled")

        assert explanation.passes[0].weights == {}

    async def test_a_losing_retry_is_still_traced(self) -> None:
        """The pass a reader most wants to see is the one that was discarded."""
        pipeline, _ = build(
            vector_hits={"wrdos": [chunk(1)], "words": [chunk(2)]},
            grades={"wrdos": RetrievalGrade.WEAK, "words": RetrievalGrade.WEAK},
            reformulator=ScriptedReformulator("words"),
        )

        explanation = await pipeline.explain(project_id=PROJECT, question="wrdos")

        # The rewrite did not grade better, so it was dropped -- and the
        # trace still shows it ran, which is the only way to see why.
        assert explanation.outcome.query == "wrdos"
        assert explanation.outcome.attempts == 1
        assert [t.query for t in explanation.passes] == ["wrdos", "words"]

    async def test_disabling_hybrid_records_no_fusion(self) -> None:
        """Empty ``fused``, not the vector order dressed up as fused."""
        pipeline, _ = build(
            vector_hits={"refund window": [chunk(1)]},
            retrieval_hybrid_enabled=False,
        )

        explanation = await pipeline.explain(project_id=PROJECT, question="refund window")

        [trace] = explanation.passes
        assert trace.fused == []
        assert list(trace.arms) == ["vector"]
