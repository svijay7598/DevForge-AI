"""Grading a retrieved set.

The grade decides three things: whether to answer, whether to spend a second
retrieval attempt, and what the user is told when the answer is a refusal.
Getting it wrong in either direction is costly -- graded too harshly, correct
answers to awkwardly-phrased questions get refused; too leniently, the retry
loop never fires and Phase 5 is Phase 4 with extra steps.
"""

from __future__ import annotations

import uuid

from app.rag.retrieval.base import RetrievalGrade
from app.rag.retrieval.grading import HeuristicGrader, content_terms
from app.vectorstore.pgvector import RetrievedChunk

# The Azure embedder's measured cut-off; see ADR-0012.
THRESHOLD = 0.73


def chunk(
    text: str, *, distance: float | None = None, sources: tuple[str, ...] = ("vector",)
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.UUID(int=1),
        document_filename="srs.pdf",
        chunk_index=0,
        text=text,
        page_start=1,
        page_end=1,
        pagination_fidelity="exact",
        embedding_model="m",
        distance=distance,
        sources=sources,
    )


def grader() -> HeuristicGrader:
    return HeuristicGrader(max_distance=THRESHOLD)


class TestContentTerms:
    def test_question_filler_is_not_corpus_vocabulary(self) -> None:
        assert content_terms("What is the refund window?") == ["refund", "window"]

    def test_identifiers_survive(self) -> None:
        assert "req-010" in content_terms("Where is REQ-010 defined?")

    def test_a_question_of_pure_filler_has_no_terms(self) -> None:
        assert content_terms("What is it about?") == []


class TestGrade:
    def test_nothing_retrieved_is_insufficient(self) -> None:
        result = grader().grade(question="refund window", chunks=[])
        assert result.grade is RetrievalGrade.INSUFFICIENT
        assert "matched" in result.reason

    def test_a_close_semantic_match_is_sufficient(self) -> None:
        # 0.38 is inside the measured answerable band of 0.3766-0.5769.
        result = grader().grade(
            question="refund window", chunks=[chunk("unrelated prose", distance=0.38)]
        )
        assert result.grade is RetrievalGrade.SUFFICIENT
        assert "0.380" in result.reason

    def test_a_match_inside_the_threshold_but_not_close_is_only_weak(self) -> None:
        """The gap Phase 4 could not see.

        0.70 is inside the 0.73 cut-off, so Phase 4 answered from it with no
        hint of doubt. It is above 85% of the threshold, so it is marginal,
        and marginal is worth one reformulated retry.
        """
        result = grader().grade(
            question="refund window", chunks=[chunk("nothing relevant", distance=0.70)]
        )
        assert result.grade is RetrievalGrade.WEAK

    def test_two_arms_agreeing_rescues_a_mediocre_distance(self) -> None:
        result = grader().grade(
            question="refund window",
            chunks=[chunk("nothing relevant", distance=0.70, sources=("vector", "keyword"))],
        )
        assert result.grade is RetrievalGrade.SUFFICIENT
        assert "independently" in result.reason

    def test_term_coverage_rescues_a_mediocre_distance(self) -> None:
        """An exact identifier embeds poorly and matches lexically perfectly."""
        result = grader().grade(
            question="What does REQ-010 say about the refund window?",
            chunks=[
                chunk(
                    "REQ-010 The refund window shall be thirty calendar days.",
                    distance=0.70,
                )
            ],
        )
        assert result.grade is RetrievalGrade.SUFFICIENT
        assert "terms" in result.reason

    def test_a_lexical_only_hit_is_weak_not_sufficient(self) -> None:
        """Nothing vouched for the meaning, so it earns a retry first."""
        result = grader().grade(
            question="zzz qqq",
            chunks=[chunk("unrelated text", distance=None, sources=("fuzzy",))],
        )
        assert result.grade is RetrievalGrade.WEAK
        assert "keyword" in result.reason

    def test_the_confident_line_sits_below_the_citation_threshold(self) -> None:
        """Pinning the relationship, not the number.

        'Worth citing' and 'worth being confident about' are different
        questions. If these ever collapse into one value, WEAK becomes
        unreachable and the retry loop silently stops running.
        """
        g = grader()
        assert g.confident_distance < g.max_distance

    def test_the_whole_measured_answerable_band_grades_sufficient(self) -> None:
        """Against the payments SRS fixture; see ADR-0012's measurement."""
        g = grader()
        for distance in (0.3766, 0.4967, 0.5769):
            result = g.grade(question="refund window", chunks=[chunk("x", distance=distance)])
            assert result.grade is RetrievalGrade.SUFFICIENT, distance

    def test_the_measured_unanswerable_band_never_grades_sufficient(self) -> None:
        g = grader()
        for distance in (0.8742, 0.9279, 0.9869):
            result = g.grade(question="capital of france", chunks=[chunk("x", distance=distance)])
            assert result.grade is not RetrievalGrade.SUFFICIENT, distance
