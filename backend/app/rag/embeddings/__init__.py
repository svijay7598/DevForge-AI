"""Text embedding."""

from app.rag.embeddings.base import (
    Embedder,
    EmbeddingError,
    EmbeddingModelUnavailableError,
)
from app.rag.embeddings.deterministic import DeterministicEmbedder
from app.rag.embeddings.factory import build_embedder, get_embedder
from app.rag.embeddings.sentence_transformer import SentenceTransformerEmbedder

__all__ = [
    "DeterministicEmbedder",
    "Embedder",
    "EmbeddingError",
    "EmbeddingModelUnavailableError",
    "SentenceTransformerEmbedder",
    "build_embedder",
    "get_embedder",
]
