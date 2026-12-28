"""Classifying a question by its shape, and what that does to the arms.

The classifier decides whether a question wants *these exact characters* or
*something that means this*. It is deliberately free -- a regular expression,
not a model call -- so the cost of being wrong is the only thing worth
testing carefully, and being wrong in the two directions costs differently:

- A missed identifier leaves Phase 5a's behaviour, which is a tie.
- A **false** identifier re-ranks an ordinary question for no reason.

The second is worse, so the tests lean on what must *not* classify as
lexical at least as hard as on what must.
"""

from __future__ import annotations

import pytest

from app.rag.retrieval.classify import QueryClass, arm_weights, classify_query


class TestLexicalQueries:
    @pytest.mark.parametrize(
        "question",
        [
            "What does REQ-010 say?",
            "REQ-010",
            "Tell me about req-010 and req-011",
            "Does ISO-9001 apply here?",
            "what changed in v2 of the spec",
        ],
    )
    def test_a_question_naming_an_identifier_wants_exact_characters(self, question: str) -> None:
        assert classify_query(question) is QueryClass.LEXICAL

    @pytest.mark.parametrize(
        "question",
        [
            'Where does it say "thirty calendar days"?',
            "Find “read-only form” in the spec",
            "What does 'restocking fee' mean here?",
        ],
    )
    def test_a_quoted_phrase_is_an_explicit_request_for_those_words(self, question: str) -> None:
        assert classify_query(question) is QueryClass.LEXICAL


class TestConceptualQueries:
    @pytest.mark.parametrize(
        "question",
        [
            "How long is the refund window?",
            "What are the security requirements?",
            "Summarise the registration flow",
            "How long is the refnud window?",
            "",
            "   ",
        ],
    )
    def test_an_ordinary_question_is_left_alone(self, question: str) -> None:
        assert classify_query(question) is QueryClass.CONCEPTUAL

    @pytest.mark.parametrize(
        "question",
        [
            "What happened in 2024?",
            "Is the limit 500 pounds?",
            "What changed between 2023 and 2025?",
        ],
    )
    def test_a_bare_number_is_not_an_identifier(self, question: str) -> None:
        """The reason this module does not share ``_IDENTIFIER`` with the
        reformulator, whose looser version matches ``2024``. Over-matching
        is harmless there and misroutes an ordinary question here."""
        assert classify_query(question) is QueryClass.CONCEPTUAL

    def test_a_misspelled_question_is_not_mistaken_for_an_identifier(self) -> None:
        assert classify_query("How long is the sytem window?") is QueryClass.CONCEPTUAL


class TestArmWeights:
    def test_a_conceptual_question_carries_no_weights_at_all(self) -> None:
        """Not a dictionary of 1.0s. Both rank identically, but returning
        nothing makes it obvious at the call site that nothing changed."""
        assert arm_weights(QueryClass.CONCEPTUAL, lexical_weight=1.5) == {}

    def test_a_lexical_question_promotes_only_the_keyword_arm(self) -> None:
        weights = arm_weights(QueryClass.LEXICAL, lexical_weight=1.5)

        assert weights == {"keyword": 1.5}

    def test_the_fuzzy_arm_is_never_promoted_for_an_identifier(self) -> None:
        """Trigram cannot tell REQ-010 from REQ-013 -- promoting it would
        add noise exactly where precision is the whole point."""
        weights = arm_weights(QueryClass.LEXICAL, lexical_weight=2.0)

        assert "fuzzy" not in weights
        assert "vector" not in weights

    def test_the_weight_is_the_configured_one(self) -> None:
        assert arm_weights(QueryClass.LEXICAL, lexical_weight=3.0) == {"keyword": 3.0}
