"""Reciprocal Rank Fusion.

Three arms return three ranked lists whose scores share no scale: a cosine
distance where lower is better, a ``ts_rank_cd`` where higher is better and
is unbounded, and a ``word_similarity`` in [0, 1]. Normalising them onto a
common scale means inventing a conversion nobody measured, and the usual
attempt -- min-max per arm -- is actively harmful here, because an arm that
returned one mediocre result has that result normalised to a perfect 1.0.

RRF sidesteps the problem by throwing the scores away and keeping only the
*order*::

    score(chunk) = sum over arms of  1 / (k + rank_in_that_arm)

Two properties matter for this corpus:

*An arm that returns nothing contributes nothing.* That is not a special
case, it falls out of the sum being over arms that actually ranked the
chunk. It is also the single most important property here: full-text
retrieval returns zero rows for any question containing a typo, and under
score-based fusion a zero would pull a good vector hit down.

*Agreement is rewarded.* A chunk ranked 3rd by vector and 2nd by keyword
scores above one ranked 1st by vector alone. For a question like "REQ-010"
that is exactly the behaviour wanted: the arms disagree about method and
agreeing anyway is evidence.

``k`` damps the advantage of the very top positions; 60 is the constant from
the original paper and is exposed as a setting for tuning, not because a
better value is known for this corpus.

**Weights.** An arm can be given more say for a question whose shape suits
it -- full text for ``REQ-010`` -- by scaling that arm's contribution before
it is summed. This is the one lever that resolves a tie, because a tie is
precisely what equal weights produce when two arms disagree symmetrically.
Weighting is applied per *question*, never globally: see
:mod:`app.rag.retrieval.classify` for what decides it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace

from app.rag.retrieval.base import FusedCandidate
from app.vectorstore.pgvector import RetrievedChunk


def reciprocal_rank_fusion(
    arms: Mapping[str, Sequence[RetrievedChunk]],
    *,
    k: int = 60,
    limit: int | None = None,
    weights: Mapping[str, float] | None = None,
) -> list[FusedCandidate]:
    """Fuse ranked lists into one, best first.

    ``arms`` maps an arm name (``vector``, ``keyword``, ``fuzzy``) to that
    arm's results *in its own rank order*. The order is the input; the
    scores on the chunks are ignored by design.

    ``weights`` scales individual arms, defaulting to 1.0 for any arm not
    named. Passing nothing, or all 1.0s, produces exactly the unweighted
    ranking -- asserted by a test, because the conceptual path must provably
    not move when routing is added.

    Ties are broken by the number of arms that found the chunk, then by its
    best rank in any arm. Without that, equal fused scores would order by
    whatever the dict happened to yield, and the same question would answer
    differently between runs. A weight is what *prevents* a tie reaching
    that fallback; the fallback stays because it cannot be relied on to.
    """
    if k < 1:
        raise ValueError("Fusion constant k must be at least 1.")
    scale = weights or {}
    if any(weight < 0 for weight in scale.values()):
        # A negative weight would mean "being ranked highly by this arm is
        # evidence against the chunk", which no caller can sensibly want and
        # which would silently invert a result set.
        raise ValueError("Arm weights must not be negative.")

    merged: dict[object, FusedCandidate] = {}
    for arm, chunks in arms.items():
        for rank, chunk in enumerate(chunks, start=1):
            candidate = merged.get(chunk.chunk_id)
            if candidate is None:
                candidate = FusedCandidate(chunk=_with_sources(chunk, arm))
                merged[chunk.chunk_id] = candidate
            else:
                # Keep whichever copy carries a distance. The same chunk can
                # arrive from the vector arm with a measured distance and
                # from a lexical arm without one; dropping the distance
                # because the lexical arm happened to be iterated second
                # would lose a real measurement.
                if candidate.chunk.distance is None and chunk.distance is not None:
                    candidate.chunk = _with_sources(chunk, arm, keep=candidate.chunk.sources)
                else:
                    candidate.chunk = _add_source(candidate.chunk, arm)
            candidate.ranks[arm] = rank

    for candidate in merged.values():
        candidate.fused_score = sum(
            scale.get(arm, 1.0) / (k + rank) for arm, rank in candidate.ranks.items()
        )

    ordered = sorted(
        merged.values(),
        key=lambda c: (-c.fused_score, -len(c.ranks), min(c.ranks.values()), str(c.chunk.chunk_id)),
    )
    return ordered[:limit] if limit is not None else ordered


def _with_sources(chunk: RetrievedChunk, arm: str, *, keep: tuple[str, ...] = ()) -> RetrievedChunk:
    sources = tuple(sorted({*keep, *chunk.sources, arm}))
    return replace(chunk, sources=sources)


def _add_source(chunk: RetrievedChunk, arm: str) -> RetrievedChunk:
    return replace(chunk, sources=tuple(sorted({*chunk.sources, arm})))
