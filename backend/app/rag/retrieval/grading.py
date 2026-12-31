"""Deciding whether what came back is worth answering from.

Phase 4 had one test: did any chunk fall inside the embedder's distance
threshold? That is a floor, not a judgement. It cannot tell a question the
corpus answers squarely from one it answers only glancingly, so a glancing
match produced a confident-looking answer and a reader had no signal that
anything was shaky.

This grader is deliberately *not* a model call. Three cheap signals turn out
to carry most of the information, and all three are explainable afterwards,
which a model's verdict would not be:

**Distance, with a margin.** The embedder's ``max_distance`` is the point
beyond which a match is not worth citing at all. Measured against the
payments SRS fixture on the Azure embedder, genuinely answerable questions
landed at 0.3766-0.5769 and unanswerable ones at 0.8742+, with the threshold
set at 0.73. So "inside the threshold" spans both the comfortable cases and
the marginal ones, and the interesting line sits lower. :data:`_CONFIDENT`
puts it at 85% of the threshold -- 0.62 for that embedder, which clears the
worst measured answerable case with room to spare.

**Agreement between arms.** A chunk that the vector index and the keyword
index both ranked highly was found by two methods that fail in different
ways. That is independent evidence, and it rescues the case where the
distance is mediocre but the document plainly uses the words asked about.

**Term coverage.** If the question's content words appear in the passage,
a middling distance is much less worrying. This is what keeps an exact
identifier like ``REQ-010`` from being graded weak merely because
identifiers embed poorly.

None of the three is sufficient alone, which is why the grade is three-valued.
``WEAK`` is not a failure: it buys one reformulated retry, and if that does
no better the weak set is still answered from. Refusing on ``WEAK`` would
throw away correct answers to awkwardly phrased questions.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.rag.retrieval.base import GradedRetrieval, RetrievalGrade
from app.vectorstore.pgvector import RetrievedChunk

#: Fraction of the embedder's cut-off below which a match is unambiguous.
#: See the module docstring for the measurement this comes from.
_CONFIDENT = 0.85

#: Content words shorter than this carry no retrieval signal.
_MIN_TERM = 3

#: Stripped before measuring coverage. Short and English-specific on purpose:
#: a real stopword list belongs in the text search configuration, which
#: Postgres already applies on the keyword arm. This only has to stop
#: question-shaped filler from counting as corpus vocabulary.
_FILLER = frozenset(
    {
        "the",
        "and",
        "for",
        "are",
        "was",
        "were",
        "what",
        "which",
        "who",
        "whom",
        "how",
        "why",
        "when",
        "where",
        "does",
        "did",
        "will",
        "shall",
        "can",
        "could",
        "should",
        "would",
        "this",
        "that",
        "these",
        "those",
        "there",
        "its",
        "it's",
        "has",
        "have",
        "had",
        "about",
        "into",
        "from",
        "with",
        "any",
        "all",
        "our",
        "your",
        "their",
        "been",
        "being",
        "much",
        "many",
        "long",
        "list",
        "tell",
        "show",
        "give",
        "describe",
        "explain",
    }
)

_WORD = re.compile(r"[a-z0-9][a-z0-9_-]*")


def content_terms(question: str) -> list[str]:
    """The words in a question that a corpus could plausibly contain."""
    return [
        word
        for word in _WORD.findall(question.lower())
        if len(word) >= _MIN_TERM and word not in _FILLER
    ]


class HeuristicGrader:
    """Grades a retrieved set from distance, agreement and term coverage."""

    def __init__(self, *, max_distance: float, confident_fraction: float = _CONFIDENT) -> None:
        self.max_distance = max_distance
        self.confident_distance = max_distance * confident_fraction

    def grade(self, *, question: str, chunks: Sequence[RetrievedChunk]) -> GradedRetrieval:
        if not chunks:
            return GradedRetrieval(
                RetrievalGrade.INSUFFICIENT,
                "Nothing in this project's documents matched the question closely enough.",
            )

        distances = [c.distance for c in chunks if c.distance is not None]
        best = min(distances) if distances else None
        agreed = any(len(c.sources) > 1 for c in chunks)
        coverage = self._coverage(question, chunks)

        if best is not None and best <= self.confident_distance:
            return GradedRetrieval(
                RetrievalGrade.SUFFICIENT,
                f"Closest passage is a strong semantic match (distance {best:.3f}).",
            )
        if agreed:
            return GradedRetrieval(
                RetrievalGrade.SUFFICIENT,
                "The semantic and keyword searches independently found the same passage.",
            )
        if coverage >= 0.5:
            return GradedRetrieval(
                RetrievalGrade.SUFFICIENT,
                f"The passages contain {coverage:.0%} of the question's terms.",
            )
        if best is None:
            # Lexical-only hits. Real, but nothing vouched for the *meaning*,
            # so it is worth one reformulated attempt before settling.
            return GradedRetrieval(
                RetrievalGrade.WEAK,
                "Found by keyword match only; no passage was a close match in meaning.",
            )
        return GradedRetrieval(
            RetrievalGrade.WEAK,
            f"Closest passage is only a loose match (distance {best:.3f}).",
        )

    def _coverage(self, question: str, chunks: Sequence[RetrievedChunk]) -> float:
        """Fraction of the question's content words present in the passages."""
        terms = content_terms(question)
        if not terms:
            return 0.0
        haystack = " ".join(c.text for c in chunks).lower()
        found = sum(1 for term in set(terms) if term in haystack)
        return found / len(set(terms))
