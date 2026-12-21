"""The embedding interface.

Everything downstream — chunking, storage, retrieval, citation — depends
only on this. Which implementation produced a vector is recorded per chunk
and checked at query time, because two embedding models do not share a
vector space and comparing across them produces distances that are
arithmetically fine and semantically meaningless.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


class EmbeddingError(RuntimeError):
    """The embedder could not produce vectors."""


class EmbeddingModelUnavailableError(EmbeddingError):
    """The configured model is not installed or its weights are missing.

    Separated from a general failure because it is an operator problem with
    a specific fix, not a bad request.
    """


@runtime_checkable
class Embedder(Protocol):
    """Turns text into vectors of a fixed dimension."""

    @property
    def model_id(self) -> str:
        """Stable identifier stored alongside every vector.

        Must change whenever the vectors change meaning, because it is the
        only thing preventing a corpus embedded by one model from being
        searched with another.
        """
        ...

    @property
    def dimension(self) -> int: ...

    @property
    def carries_semantics(self) -> bool:
        """Whether similarity in this space reflects *meaning*.

        False for lexical or stand-in backends. Surfaced in the API so a
        user is never shown a confident citation produced by a model that
        cannot tell a synonym from a stranger.
        """
        ...

    @property
    def max_distance(self) -> float:
        """Cosine distance beyond which a match is not worth returning.

        A property of the *embedder*, not a global tuning knob, because
        different vector spaces are not on the same scale. A dense semantic
        model packs related text into a narrow band of distances; a sparse
        lexical one leaves unrelated text at exactly 1.0 and related text
        not far below it. One global threshold therefore either throws away
        every result in one backend or accepts everything in the other —
        a miscalibration that looks, from the outside, exactly like
        "retrieval is broken".
        """
        ...

    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...
