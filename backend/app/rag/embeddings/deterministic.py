"""A hashed bag-of-words embedder.

This exists so the entire retrieval stack — ingestion, pgvector, the
tenant pre-filter, ranking, citation rendering — can be built, tested and
demonstrated without downloading a 420 MB model. CI runs on it, and so does
any environment that cannot reach the model host.

It is **not** a stand-in that produces noise. It is the classical hashing
trick: tokenise, hash each token into one of ``dimension`` buckets with a
sign, weight by sublinear term frequency, L2-normalise. Two texts that share
vocabulary genuinely come out close together, so a retrieval test asserting
"this query finds that chunk" is testing retrieval rather than testing
nothing.

What it cannot do is match a synonym, resolve a pronoun, or understand a
paraphrase — ``carries_semantics`` is False and
``validate_runtime_settings`` refuses to let it run in production. The
distinction matters: a lexical match dressed up as a semantic one would
produce confident citations for questions it never actually understood.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter

from app.rag.embeddings.base import Embedder

MODEL_ID = "hashed-bow-v1"

_TOKEN = re.compile(r"[a-z0-9]+")
#: Words carrying no retrieval signal. A short list on purpose — aggressive
#: stop-word removal hurts more than it helps once terms are weighted.
_STOP_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
    ]
)


class DeterministicEmbedder(Embedder):
    def __init__(self, dimension: int = 768) -> None:
        if dimension <= 0:
            raise ValueError("dimension must be positive")
        self._dimension = dimension

    @property
    def model_id(self) -> str:
        return MODEL_ID

    @property
    def dimension(self) -> int:
        return self._dimension

    @property
    def carries_semantics(self) -> bool:
        return False

    @property
    def max_distance(self) -> float:
        """Measured, not guessed — and only just good enough.

        Against the payments SRS fixture, questions the document answers
        land between 0.79 and 0.92; questions it does not answer land
        between 0.92 and 1.00. Those ranges touch. Hashing 768 buckets
        means unrelated vocabulary still collides, so there is no cut-off
        that separates the two cleanly.

        0.93 keeps most real matches and rejects most noise, which is the
        best a lexical stand-in can offer. It is not the behaviour of the
        real model, and that is precisely what ``carries_semantics`` is
        there to tell the user.
        """
        return 0.93

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._vector(text)

    # ------------------------------------------------------------------ core
    def _vector(self, text: str) -> list[float]:
        counts = Counter(
            token for token in _TOKEN.findall(text.lower()) if token not in _STOP_WORDS
        )
        vector = [0.0] * self._dimension
        for token, count in counts.items():
            bucket, sign = self._bucket(token)
            # Sublinear scaling: a word repeated twenty times is not twenty
            # times as indicative as one appearing once.
            vector[bucket] += sign * (1.0 + math.log(count))

        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            # No usable tokens — an empty string, punctuation, or an entirely
            # stop-worded line. A zero vector has undefined cosine distance,
            # so return a fixed unit vector instead: it matches nothing in
            # particular rather than matching everything or erroring.
            vector[0] = 1.0
            return vector
        return [value / norm for value in vector]

    def _bucket(self, token: str) -> tuple[int, float]:
        """Map a token to a bucket and a sign.

        blake2b rather than ``hash()``: Python salts string hashing per
        process, so ``hash()`` would give a different vector on every
        restart and the stored corpus would stop matching new queries.
        """
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "big")
        bucket = value % self._dimension
        # Signed hashing keeps collisions from systematically inflating a
        # bucket; two different words landing together tend to cancel.
        sign = 1.0 if (value >> 63) & 1 else -1.0
        return bucket, sign
