"""Rewriting a question that retrieved badly.

The case driving all of this is real and was typed into the running
application: *"what is the sytem requirements"*. Full-text search returned
**zero rows** for it. One transposed character took the keyword arm from
useful to silent.

The repair is drawn from the corpus, never from a dictionary, and the tests
that matter most here are the ones pinning what it must *not* do: invent a
word the documents do not contain, or "correct" an identifier.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import pytest

from app.core.config import Settings
from app.rag.retrieval.reformulate import CorpusReformulator, strip_question_frame

PROJECT = uuid.UUID(int=42)

#: Read from the real settings rather than hardcoded, so that raising the
#: production floor past the point where it can fix a transposed character
#: fails here instead of silently in the field.
FLOOR = Settings(_env_file=None).retrieval_vocabulary_min_similarity


class FakeLexical:
    """Stands in for the corpus vocabulary lookup.

    ``words`` is the corpus. The fake applies the same rule the SQL does:
    return the closest word above a similarity floor, which for a word the
    corpus already contains is that word itself.
    """

    def __init__(self, words: Sequence[str], *, floor: float = FLOOR) -> None:
        self.words = [w.lower() for w in words]
        self.floor = floor
        self.calls: list[list[str]] = []

    async def vocabulary(self, *, project_id: uuid.UUID, terms: Sequence[str]) -> dict[str, str]:
        self.calls.append(list(terms))
        out: dict[str, str] = {}
        for term in terms:
            best, score = None, 0.0
            for word in self.words:
                s = _trigram(term, word)
                if s > score:
                    best, score = word, s
            if best is not None and score > self.floor:
                out[term] = best
        return out


def _trigram(a: str, b: str) -> float:
    """Rough stand-in for Postgres ``similarity``; order-insensitive."""

    def grams(word: str) -> set[str]:
        padded = f"  {word} "
        return {padded[i : i + 3] for i in range(len(padded) - 2)}

    ga, gb = grams(a), grams(b)
    return len(ga & gb) / len(ga | gb) if ga | gb else 0.0


class TestStripQuestionFrame:
    @pytest.mark.parametrize(
        ("asked", "expected"),
        [
            ("What is the refund window?", "refund window"),
            ("How long is the refund window?", "refund window"),
            ("Tell me about the payment flow", "the payment flow"),
            ("What are the system requirements", "system requirements"),
            ("describe the architecture", "architecture"),
        ],
    )
    def test_a_leading_frame_is_removed(self, asked: str, expected: str) -> None:
        assert strip_question_frame(asked).lower() == expected

    def test_a_bare_noun_phrase_is_left_alone(self) -> None:
        assert strip_question_frame("refund window") == "refund window"

    def test_a_frame_in_the_middle_is_not_touched(self) -> None:
        """Only a *leading* frame is filler. Mid-sentence it carries meaning."""
        asked = "the clause that says what is the refund window"
        assert strip_question_frame(asked) == asked


class TestRepair:
    async def test_the_typo_that_motivated_this_is_repaired(self) -> None:
        lexical = FakeLexical(["system", "requirements", "refund", "window"])
        reformulator = CorpusReformulator(lexical)  # type: ignore[arg-type]

        rewritten = await reformulator.reformulate(
            project_id=PROJECT, question="what is the sytem requirements"
        )

        assert rewritten is not None
        assert "system" in rewritten
        assert "sytem" not in rewritten

    async def test_a_word_the_corpus_contains_is_left_alone(self) -> None:
        lexical = FakeLexical(["system", "requirements"])
        reformulator = CorpusReformulator(lexical)  # type: ignore[arg-type]

        rewritten = await reformulator.reformulate(
            project_id=PROJECT, question="system requirements"
        )

        # Nothing to strip and nothing to repair -> no second search.
        assert rewritten is None

    async def test_a_word_with_no_close_corpus_match_is_not_invented(self) -> None:
        """The property that separates this from a spell-checker.

        'kubernetes' is nothing like any word in a payments corpus. The
        honest result is to leave it alone and let retrieval come back
        empty, not to swap in whichever corpus word is least unlike it.
        """
        lexical = FakeLexical(["refund", "window", "merchant"])
        reformulator = CorpusReformulator(lexical)  # type: ignore[arg-type]

        rewritten = await reformulator.reformulate(project_id=PROJECT, question="kubernetes")

        assert rewritten is None

    async def test_an_identifier_is_never_repaired(self) -> None:
        """REQ-010 and REQ-013 are trigram-identical and mean different things."""
        lexical = FakeLexical(["req-013", "refund"])
        reformulator = CorpusReformulator(lexical)  # type: ignore[arg-type]

        await reformulator.reformulate(project_id=PROJECT, question="REQ-010 refund")

        assert all("req-010" not in call for call in lexical.calls)

    async def test_the_corpus_is_asked_once_for_the_whole_question(self) -> None:
        """Splitting every chunk into words is a scan; doing it per word
        turned a rare path into an expensive one."""
        lexical = FakeLexical(["refund", "window", "merchant", "settlement"])
        reformulator = CorpusReformulator(lexical)  # type: ignore[arg-type]

        await reformulator.reformulate(
            project_id=PROJECT,
            question="what is the refund window for a merchant settlement",
        )

        assert len(lexical.calls) == 1

    async def test_a_rewrite_identical_to_the_question_is_not_offered(self) -> None:
        lexical = FakeLexical(["refund", "window"])
        reformulator = CorpusReformulator(lexical)  # type: ignore[arg-type]

        assert await reformulator.reformulate(project_id=PROJECT, question="refund window") is None

    async def test_a_question_of_pure_filler_offers_nothing(self) -> None:
        lexical = FakeLexical(["refund"])
        reformulator = CorpusReformulator(lexical)  # type: ignore[arg-type]

        assert (
            await reformulator.reformulate(project_id=PROJECT, question="what is it about?") is None
        )
