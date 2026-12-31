"""What kind of question is this, and which arm should therefore count more.

Phase 5a weighted all three arms equally because it had no idea what it was
answering. That produced a measurable defect, recorded in ADR-0013: asked
*"What does REQ-010 say?"*, the keyword arm ranks the right chunk first and
the vector arm ranks it third, both candidates score ``1/61 + 1/63`` — an
exact tie — and the winner is decided by chunk UUID.

Measured on the fixture while designing this:

===================  ==============  ===================  ==================
keyword arm weight   REQ-010 chunk   the other candidate  outcome
===================  ==============  ===================  ==================
1.0 (Phase 5a)       0.03227         0.03227              tie, UUID decides
1.5                  0.04046         0.04020              right chunk wins
2.0                  0.04866         0.04814              right chunk wins
===================  ==============  ===================  ==================

Classification here is **deterministic and free**. No model call, no round
trip, nothing to configure. A question's *shape* is enough to tell the two
cases apart, and a model asked to do it would cost a call on every question
to answer something a regular expression already knows.

Two classes earn their keep. A third — "contains a word the corpus does not
have", to favour the fuzzy arm — was rejected: it needs a ``vocabulary()``
round trip on every question, where reformulation pays that only on a retry,
and Phase 5a already demonstrated fusion handling ``refnud`` without it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import StrEnum


class QueryClass(StrEnum):
    """How a question wants to be matched."""

    #: Contains an identifier or a quoted phrase. The asker wants *those
    #: characters*, not something that means the same thing.
    LEXICAL = "lexical"
    #: Everything else. Weighted exactly as Phase 5a weighted it, so the
    #: ordinary path does not move.
    CONCEPTUAL = "conceptual"


#: A token that is a name rather than a word: it carries both letters and
#: digits (``REQ-010``, ``ISO-9001``, ``v2.1``).
#:
#: Deliberately **stricter** than ``_IDENTIFIER`` in :mod:`.reformulate`,
#: which matches a bare number too. The two look like the same predicate and
#: are not, because over-matching costs them different things. There,
#: over-matching means declining to repair a token, which is harmless. Here
#: it means re-ranking the whole result set, so treating "What happened in
#: 2024?" as a demand for exact characters would misroute an ordinary
#: question. Sharing one regex would have quietly imported that bug.
IDENTIFIER = re.compile(r"^(?=[a-z0-9_-]*[a-z])(?=[a-z0-9_-]*[0-9])[a-z0-9][a-z0-9_-]*$", re.I)

#: A phrase the asker put in quotes, straight or curly. Quoting something is
#: an explicit request for those words.
_QUOTED = re.compile(r"\"[^\"]{2,}\"|'[^']{3,}'|“[^”]{2,}”")


#: Tokens, keeping internal hyphens so ``REQ-010`` survives as one word.
#:
#: This deliberately does not reuse ``content_terms`` from :mod:`.grading`,
#: which drops anything shorter than three characters and every stopword.
#: Both are right for measuring term coverage and wrong here: ``v2`` and
#: ``H1`` are real identifiers, and no stopword can match :data:`IDENTIFIER`
#: anyway, so that filtering would cost real matches to remove nothing.
_TOKEN = re.compile(r"[a-z0-9][a-z0-9_-]*", re.IGNORECASE)


def classify_query(question: str) -> QueryClass:
    """Classify by shape alone. Never raises, never does IO."""
    if _QUOTED.search(question):
        return QueryClass.LEXICAL
    if any(IDENTIFIER.match(token) for token in _TOKEN.findall(question)):
        return QueryClass.LEXICAL
    return QueryClass.CONCEPTUAL


def arm_weights(query_class: QueryClass, *, lexical_weight: float) -> Mapping[str, float]:
    """How much each arm's opinion counts for this question.

    Only the keyword arm is boosted for a lexical query, and only the keyword
    arm. Trigram is *bad* at identifiers in a way that is easy to demonstrate
    — ``REQ-010`` and ``REQ-013`` score almost identically — so promoting it
    alongside full text would add noise exactly where precision is wanted.

    A conceptual question returns no weights at all rather than a dictionary
    of 1.0s. Both produce the same ranking; returning nothing makes it
    obvious at the call site that the ordinary path is untouched.
    """
    if query_class is QueryClass.LEXICAL:
        return {"keyword": lexical_weight}
    return {}
