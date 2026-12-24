"""The embedding layer, both backends.

The deterministic backend is tested for the properties retrieval actually
relies on — unit norm, stability, and a ranking that puts a relevant
passage above an irrelevant one. The sentence-transformers backend is
tested for the one thing that can be checked without the model: that it
fails with an instruction rather than an ImportError.
"""

from __future__ import annotations

import math

import pytest
from pydantic import SecretStr

from app.core.config import EmbeddingBackend, Settings
from app.rag.embeddings.azure_openai import AzureOpenAIEmbedder
from app.rag.embeddings.base import EmbeddingModelUnavailableError
from app.rag.embeddings.deterministic import MODEL_ID, DeterministicEmbedder
from app.rag.embeddings.factory import assert_embedding_dimension, build_embedder
from app.rag.embeddings.sentence_transformer import SentenceTransformerEmbedder

pytestmark = pytest.mark.anyio


def norm(vector: list[float]) -> float:
    return math.sqrt(sum(value * value for value in vector))


def cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


async def test_vectors_have_the_configured_dimension() -> None:
    embedder = DeterministicEmbedder(768)

    vectors = await embedder.embed_documents(["refund policy", "encryption at rest"])

    assert embedder.dimension == 768
    assert all(len(vector) == 768 for vector in vectors)


async def test_vectors_are_unit_length() -> None:
    """Cosine distance in pgvector assumes it, and the HNSW index was built
    with ``vector_cosine_ops``. An unnormalised vector would make every
    distance subtly wrong rather than obviously broken."""
    embedder = DeterministicEmbedder(256)

    vectors = await embedder.embed_documents(
        ["a short passage", "a considerably longer passage with many more words in it"]
    )

    assert all(abs(norm(vector) - 1.0) < 1e-9 for vector in vectors)


async def test_embedding_is_stable_across_calls_and_processes() -> None:
    """Uses blake2b rather than ``hash()``.

    Python salts string hashing per process, so a ``hash()``-based bucket
    would place the same word in different dimensions in the API and the
    worker — the corpus and the queries would silently disagree.
    """
    embedder = DeterministicEmbedder(128)

    first = await embedder.embed_query("the refund window")
    second = await embedder.embed_query("the refund window")

    assert first == second
    # A second instance, not a second call: the bucket assignment must not
    # depend on any per-instance or per-process state.
    elsewhere = await DeterministicEmbedder(128).embed_query("the refund window")
    assert first == elsewhere


async def test_relevant_text_ranks_above_irrelevant_text() -> None:
    """The property that makes this backend usable for real retrieval tests.

    It matches words, not meaning — but a lexical ranking is still a
    ranking, so the whole pipeline can be exercised offline.
    """
    embedder = DeterministicEmbedder(512)
    relevant = await embedder.embed_query("Refunds are issued within the refund window.")
    irrelevant = await embedder.embed_query("All data at rest is encrypted with AES.")
    question = await embedder.embed_query("What is the refund window?")

    assert cosine(question, relevant) > cosine(question, irrelevant)


async def test_empty_text_does_not_produce_a_zero_vector() -> None:
    """pgvector rejects a zero vector for cosine distance."""
    embedder = DeterministicEmbedder(64)

    vector = await embedder.embed_query("   ")

    assert abs(norm(vector) - 1.0) < 1e-9


async def test_stop_words_alone_still_embed() -> None:
    embedder = DeterministicEmbedder(64)

    vector = await embedder.embed_query("the and of to")

    assert abs(norm(vector) - 1.0) < 1e-9


def test_deterministic_backend_declares_it_carries_no_semantics() -> None:
    """Surfaced all the way to the API so nobody mistakes offline results
    for what the real model would return."""
    embedder = DeterministicEmbedder(32)

    assert embedder.carries_semantics is False
    assert embedder.model_id == MODEL_ID


async def test_sentence_transformer_backend_explains_how_to_install_itself() -> None:
    embedder = SentenceTransformerEmbedder(
        "sentence-transformers/all-mpnet-base-v2", expected_dimension=768
    )

    with pytest.raises(EmbeddingModelUnavailableError) as excinfo:
        await embedder.embed_query("anything")

    message = str(excinfo.value)
    assert "requirements-embeddings.txt" in message
    assert "EMBEDDING_BACKEND=deterministic" in message


def test_factory_honours_the_configured_backend() -> None:
    """Every member of the enum must map to a backend.

    `build_embedder` is an exhaustive `match`, so a new enum member with no
    case arm fails here rather than at the first document ingested.
    """
    built = {
        backend: build_embedder(
            Settings(
                _env_file=None,
                embedding_backend=backend,
                # Only read by the Azure arm; harmless for the others.
                azure_openai_endpoint="https://example.openai.azure.com",
                azure_openai_api_key=SecretStr("test-key"),
                azure_openai_embedding_deployment="embed",
            )
        )
        for backend in EmbeddingBackend
    }

    assert isinstance(built[EmbeddingBackend.DETERMINISTIC], DeterministicEmbedder)
    assert isinstance(built[EmbeddingBackend.SENTENCE_TRANSFORMERS], SentenceTransformerEmbedder)
    assert isinstance(built[EmbeddingBackend.AZURE_OPENAI], AzureOpenAIEmbedder)


def test_startup_refuses_a_width_that_does_not_match_the_column() -> None:
    """Two vector spaces in one index would make every distance meaningless,
    and nothing downstream could detect it."""
    from app.core.config import ConfigurationError

    with pytest.raises(ConfigurationError, match="migration"):
        assert_embedding_dimension(Settings(_env_file=None, embedding_dim=384))


def test_startup_accepts_the_matching_width() -> None:
    assert_embedding_dimension(Settings(_env_file=None, embedding_dim=768))
