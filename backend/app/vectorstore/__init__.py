"""pgvector access.

Isolated from the repository layer because similarity search is not CRUD: it
needs session-level index parameters, an operator class that has to match the
one the index was built with, and a hard rule about tenant filtering that is
easier to guard in one small module than to re-check in every caller.
"""

from app.vectorstore.pgvector import (
    EmbeddingSpaceMismatchError,
    EmptyCorpusError,
    PgVectorStore,
    RetrievedChunk,
    VectorStoreError,
)

__all__ = [
    "EmbeddingSpaceMismatchError",
    "EmptyCorpusError",
    "PgVectorStore",
    "RetrievedChunk",
    "VectorStoreError",
]
