"""Rewriting a question that retrieved badly.

Two transformations, both deterministic, both cheap, applied in this order.

**Strip the question frame.** "What is the refund window?" carries three
words that matter and three that do not. The keyword arm has to match
lexemes, and "what", "is" and "the" are either stopwords or noise; the
vector arm does better with the frame removed too, because the embedding of
a bare noun phrase sits closer to the prose of a specification than the
embedding of a question does. This is the cheap half and it almost always
applies.

**Repair words the corpus does not contain.** This is the half that matters,
and the reason it is here is concrete: a real question typed into this
application was *"what is the sytem requirements"*. Full-text search
returned zero rows for it -- a single transposed character took the keyword
arm from useful to silent. Trigram similarity against the project's own text
scores ``sytem`` at 0.737 against passages containing ``system``.

The replacement is drawn from the corpus, never from a dictionary. That
distinction is the whole point: a spell-checker would happily "correct" a
product name, an acronym or a requirement identifier into an ordinary
English word, and the user would get confident answers about something they
did not ask. A corpus-derived repair can only ever suggest a word the
documents actually contain, so the worst case is that it suggests nothing.

Returning ``None`` means "I have nothing better", and the pipeline stops
rather than spending a second search on an identical query.
"""

from __future__ import annotations

import re
import uuid

from app.core.logging import get_logger
from app.rag.retrieval.grading import content_terms
from app.vectorstore.lexical import PgLexicalStore

logger = get_logger(__name__)

#: Leading question frames, longest first so "what is the" wins over "what".
_FRAMES = (
    "can you tell me",
    "could you tell me",
    "i would like to know",
    "please tell me",
    "tell me about",
    "what are the",
    "what is the",
    "what does the",
    "how long is the",
    "how many of the",
    "how much of the",
    "who is the",
    "when is the",
    "where is the",
    "which of the",
    "what are",
    "what is",
    "how long",
    "how many",
    "how much",
    "tell me",
    "describe the",
    "explain the",
    "list the",
    "show me",
)

#: Left alone by the repair step. A requirement identifier is exactly the
#: kind of token trigram matching is bad at (REQ-010 and REQ-013 score
#: identically) and exactly the kind the keyword arm is good at, so touching
#: it can only do harm.
_IDENTIFIER = re.compile(r"^[a-z]*[0-9][a-z0-9_-]*$|^[a-z]+-[0-9]+$", re.IGNORECASE)

_TRAILING = " ?!."


def strip_question_frame(question: str) -> str:
    """Remove a leading interrogative frame, if there is one."""
    cleaned = question.strip().strip(_TRAILING).strip()
    lowered = cleaned.lower()
    for frame in _FRAMES:
        if lowered.startswith(frame + " "):
            return cleaned[len(frame) :].strip()
    return cleaned


class CorpusReformulator:
    """Repairs a query against the vocabulary of the project's own documents."""

    def __init__(self, lexical: PgLexicalStore) -> None:
        self.lexical = lexical

    async def reformulate(self, *, project_id: uuid.UUID, question: str) -> str | None:
        framed = strip_question_frame(question)
        repaired = await self._repair_terms(project_id=project_id, question=framed)

        candidate = repaired if repaired is not None else framed
        if candidate.strip().lower() == question.strip().lower():
            # Nothing changed. Searching again would cost a round trip to
            # produce the identical result.
            return None
        if not content_terms(candidate):
            # Stripping the frame from "what is it about?" leaves "it about",
            # which is different from the question and completely useless to
            # search for. A rewrite has to leave something worth retrieving.
            return None
        return candidate

    async def _repair_terms(self, *, project_id: uuid.UUID, question: str) -> str | None:
        """Swap unknown words for the closest word the corpus contains."""
        terms = [
            term for term in dict.fromkeys(content_terms(question)) if not _IDENTIFIER.match(term)
        ]
        if not terms:
            return None

        closest = await self.lexical.vocabulary(project_id=project_id, terms=terms)
        # A term the corpus already contains comes back mapped to itself.
        replacements = {term: word for term, word in closest.items() if word != term}
        if not replacements:
            return None

        repaired = question
        for wrong, right in replacements.items():
            repaired = re.sub(rf"\b{re.escape(wrong)}\b", right, repaired, flags=re.IGNORECASE)

        logger.info(
            "retrieval_query_repaired",
            project_id=str(project_id),
            # The words, not the question: a question can carry confidential
            # content and this line exists to diagnose retrieval, not to
            # record what anybody asked.
            replacements=sorted(f"{k}->{v}" for k, v in replacements.items()),
        )
        return repaired
