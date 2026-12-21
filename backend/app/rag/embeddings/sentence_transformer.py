"""The mandated local embedding model.

``sentence-transformers/all-mpnet-base-v2``, 768 dimensions, running on the
CPU inside our own process. Free, no quota, no rate limit, and — the part
that matters most for this product — **no document content leaves the
network**. Uploaded BRDs and SRSs are customer-confidential; sending every
chunk of them to a hosted embedding API is a decision an operator has to
make deliberately, not a default.

The import is deferred to first use. ``sentence-transformers`` pulls torch,
which is installed from `requirements-embeddings.txt` only when the image is
built for it, so importing at module scope would make the entire application
unimportable wherever that step was skipped. See docs/adr/0010.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import anyio

from app.core.logging import get_logger
from app.rag.embeddings.base import Embedder, EmbeddingError, EmbeddingModelUnavailableError

if TYPE_CHECKING:  # pragma: no cover - typing only
    pass

logger = get_logger(__name__)


class SentenceTransformerEmbedder(Embedder):
    def __init__(
        self,
        model_name: str,
        *,
        expected_dimension: int,
        cache_dir: str | None = None,
        batch_size: int = 16,
    ) -> None:
        self._model_name = model_name
        self._expected_dimension = expected_dimension
        self._cache_dir = cache_dir or None
        self._batch_size = batch_size
        self._model: Any | None = None

    @property
    def model_id(self) -> str:
        return self._model_name

    @property
    def dimension(self) -> int:
        return self._expected_dimension

    @property
    def carries_semantics(self) -> bool:
        return True

    @property
    def max_distance(self) -> float:
        """Normalised mpnet embeddings put related text well under 0.75.

        Unrelated sentence pairs cluster around 0.8-1.0 in this space, so
        0.75 discards most of what would be noise while keeping loose
        paraphrases. Overridable through ``RETRIEVAL_MAX_DISTANCE`` once
        there is a real corpus to measure against — see ADR-0011.
        """
        return 0.75

    # ----------------------------------------------------------------- model
    def _load(self) -> Any:
        """Load the model once, with a failure message an operator can act on."""
        if self._model is not None:
            return self._model

        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise EmbeddingModelUnavailableError(
                "sentence-transformers is not installed. Install "
                "backend/requirements-embeddings.txt, or set "
                "EMBEDDING_BACKEND=deterministic for offline use."
            ) from exc

        try:
            model = SentenceTransformer(self._model_name, cache_folder=self._cache_dir)
        except Exception as exc:  # noqa: BLE001 - hub errors are not a fixed type
            raise EmbeddingModelUnavailableError(
                f"Could not load '{self._model_name}'. The weights must be present "
                "locally or huggingface.co must be reachable. Set "
                "EMBEDDING_CACHE_DIR to a directory holding them for an offline "
                f"deployment. Underlying error: {type(exc).__name__}"
            ) from exc

        actual = int(model.get_sentence_embedding_dimension() or 0)
        if actual != self._expected_dimension:
            # Fatal rather than adaptive. The pgvector column is a fixed
            # width; a model of a different size either fails to insert or,
            # worse, gets truncated into a vector space that is not the one
            # the corpus was built in.
            raise EmbeddingError(
                f"'{self._model_name}' produces {actual}-dimensional vectors but "
                f"EMBEDDING_DIM is {self._expected_dimension}. These are different "
                "vector spaces; change one to match the other and re-embed."
            )

        logger.info(
            "embedding_model_loaded",
            model=self._model_name,
            dimension=actual,
            max_seq_length=getattr(model, "max_seq_length", None),
        )
        self._model = model
        return model

    # ------------------------------------------------------------- embedding
    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return await self._encode(texts)

    async def embed_query(self, text: str) -> list[float]:
        vectors = await self._encode([text])
        return vectors[0]

    async def _encode(self, texts: list[str]) -> list[list[float]]:
        def run() -> list[list[float]]:
            model = self._load()
            # normalize_embeddings=True so cosine distance is a dot product
            # and pgvector's <=> operator behaves as expected.
            vectors = model.encode(
                texts,
                batch_size=self._batch_size,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
            return [[float(value) for value in row] for row in vectors]

        # Encoding is CPU-bound and synchronous. Running it inline would stall
        # the event loop for every other request in the process.
        return await anyio.to_thread.run_sync(run)
