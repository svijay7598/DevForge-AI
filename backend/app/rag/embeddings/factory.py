"""Choosing the embedder.

The choice is explicit configuration, never a fallback. An embedder that
silently degraded to a lexical stand-in when the real model failed to load
would keep serving answers, keep citing pages, and be wrong in a way nobody
would notice until someone checked a citation by hand.
"""

from __future__ import annotations

from functools import lru_cache

from app.core.config import (
    ConfigurationError,
    EmbeddingBackend,
    Settings,
    get_settings,
)
from app.models.rag import EMBEDDING_DIMENSIONS
from app.rag.embeddings.azure_openai import AzureOpenAIEmbedder
from app.rag.embeddings.base import Embedder
from app.rag.embeddings.deterministic import DeterministicEmbedder
from app.rag.embeddings.sentence_transformer import SentenceTransformerEmbedder


def assert_embedding_dimension(settings: Settings) -> None:
    """Reconcile the configured width with the one the column was built at.

    Called from the application lifespan, and fatal in *every* environment —
    unlike the other configuration checks, which are advisory outside
    production. The reason is that a mismatch has no safe degraded mode.
    pgvector rejects a wrong-width insert outright, so ingestion would fail
    on the first chunk; worse, if the column were ever rebuilt to match a
    changed setting, old and new vectors would share one index while living
    in different vector spaces, and every distance computed across them
    would be arithmetically valid and semantically meaningless.

    Changing the width is therefore a migration, not a setting.
    """
    if settings.embedding_dim != EMBEDDING_DIMENSIONS:
        raise ConfigurationError(
            f"EMBEDDING_DIM is {settings.embedding_dim}, but the "
            f"document_chunks.embedding column is vector({EMBEDDING_DIMENSIONS}). "
            "Changing the embedding width requires a migration that rebuilds "
            "the column and re-embeds the corpus; it cannot be done from "
            "configuration alone."
        )


def build_embedder(settings: Settings) -> Embedder:
    match settings.embedding_backend:
        case EmbeddingBackend.SENTENCE_TRANSFORMERS:
            return SentenceTransformerEmbedder(
                settings.embedding_model,
                expected_dimension=settings.embedding_dim,
                cache_dir=settings.embedding_cache_dir or None,
                batch_size=settings.embedding_batch_size,
            )
        case EmbeddingBackend.AZURE_OPENAI:
            return AzureOpenAIEmbedder(
                endpoint=settings.azure_openai_endpoint,
                api_key=settings.azure_openai_api_key,
                deployment=settings.azure_openai_embedding_deployment,
                model=settings.azure_openai_embedding_model,
                dimensions=settings.embedding_dim,
                api_version=settings.azure_openai_embedding_api_version,
                batch_size=settings.embedding_batch_size,
                timeout=settings.azure_openai_embedding_timeout_seconds,
            )
        case EmbeddingBackend.DETERMINISTIC:
            return DeterministicEmbedder(settings.embedding_dim)


@lru_cache(maxsize=1)
def get_embedder() -> Embedder:
    """Process-wide embedder.

    Cached because the real implementation holds several hundred megabytes
    of model weights; building one per request would be ruinous.
    """
    return build_embedder(get_settings())
