"""Azure OpenAI embeddings over HTTPS.

The third backend, and the first one that produces real semantics on this
machine. ``huggingface.co`` is unreachable from this network, and that blocks
*every* open-weight model rather than just the mandated one — the weights all
travel through the same channel. Calling a hosted model sidesteps the channel
entirely: nothing is downloaded, no torch, no CUDA runtime in the image.

The trade-off is explicit and is the whole reason this is opt-in: unlike
``deterministic`` and ``sentence-transformers``, **this backend sends chunk
text off the machine**. See docs/adr/0012 for why that is acceptable here and
what would make it unacceptable again.

Implemented against ``httpx`` rather than the ``openai`` SDK or
``langchain-openai``. The call is a single POST, ``httpx`` is already a hard
dependency, and avoiding the SDK keeps ``app.rag.embeddings`` free of any
langchain import — so none of the import-linter contracts have to grow an
exception.
"""

from __future__ import annotations

import math
import ssl
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

import anyio
import httpx
from pydantic import SecretStr

from app.core.logging import get_logger
from app.rag.embeddings.base import Embedder, EmbeddingError, EmbeddingModelUnavailableError

logger = get_logger(__name__)

#: Azure returns 429 with a `Retry-After` on quota exhaustion, which is the
#: dominant failure on a small deployment. Three attempts covers a transient
#: burst without turning a sustained outage into a long stall.
DEFAULT_MAX_ATTEMPTS = 3
#: Used when a retryable response carries no usable `Retry-After`.
_BACKOFF_SECONDS = (1.0, 4.0)
#: A single request's wait is capped so one hostile header cannot park an
#: ingestion job for an hour.
_MAX_RETRY_AFTER_SECONDS = 60.0


class AzureOpenAIEmbedder(Embedder):
    """``text-embedding-3-small`` (or any text-embedding-3 model) on Azure."""

    def __init__(
        self,
        *,
        endpoint: str,
        api_key: SecretStr,
        deployment: str,
        model: str,
        dimensions: int,
        api_version: str,
        batch_size: int = 16,
        timeout: float = 30.0,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = anyio.sleep,
    ) -> None:
        if not endpoint.strip() or not api_key.get_secret_value().strip() or not deployment.strip():
            # Belt and braces: `validate_runtime_settings` reports this at
            # startup with a friendlier message. Raising here too means the
            # class cannot be constructed into a broken state by a caller
            # that bypassed configuration.
            raise EmbeddingModelUnavailableError(
                "Azure OpenAI embeddings need AZURE_OPENAI_ENDPOINT, "
                "AZURE_OPENAI_API_KEY and AZURE_OPENAI_EMBEDDING_DEPLOYMENT."
            )

        self._endpoint = endpoint.rstrip("/")
        self._api_key = api_key
        self._deployment = deployment
        self._model = model
        self._dimensions = dimensions
        self._api_version = api_version
        self._batch_size = max(1, batch_size)
        self._timeout = timeout
        self._max_attempts = max(1, max_attempts)
        self._transport = transport
        self._sleep = sleep
        self._client: httpx.AsyncClient | None = None

    # ------------------------------------------------------------- identity
    @property
    def model_id(self) -> str:
        """Corpus identity: provider, model and width.

        The *deployment* name and the endpoint are deliberately absent. Both
        are environment-specific — the same model is routinely deployed under
        different names in dev and prod — and including either would make two
        identical vectors look like different vector spaces, silently
        partitioning a corpus that is in fact perfectly searchable. The width
        *is* included because 768 and 1536 genuinely are different spaces.
        """
        return f"azure-openai:{self._model}:{self._dimensions}"

    @property
    def dimension(self) -> int:
        return self._dimensions

    @property
    def carries_semantics(self) -> bool:
        return True

    @property
    def max_distance(self) -> float:
        """Measured against the payments SRS fixture, not inherited.

        Cosine distance from each question to its nearest chunk:

        ============  ======  ======  ======
        question      min     mean    max
        ============  ======  ======  ======
        answerable    0.3766  0.4967  0.5769
        unanswerable  0.8742  0.9279  0.9869
        ============  ======  ======  ======

        The groups separate cleanly with a gap of 0.297 — unlike the
        deterministic backend, whose ranges touch (ADR-0010). 0.73 is the
        midpoint, which keeps a margin of roughly 0.15 on both sides rather
        than hugging either edge.

        Caveat worth keeping in view: this is a four-chunk fixture. A larger
        corpus gives an unrelated question more chances at a spurious near
        match, which pushes the unanswerable floor down and narrows the gap.
        Re-measure on real data before trusting it at scale;
        ``RETRIEVAL_MAX_DISTANCE`` overrides it meanwhile.
        """
        return 0.73

    # -------------------------------------------------------------- embedding
    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            # No request at all. An empty document is a legitimate outcome of
            # extraction, not an error, and Azure rejects an empty `input`.
            return []

        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            vectors.extend(await self._embed_batch(texts[start : start + self._batch_size]))
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        vectors = await self._embed_batch([text])
        return vectors[0]

    # ---------------------------------------------------------------- client
    def _ensure_client(self) -> httpx.AsyncClient:
        """Built on first use and reused.

        Deferred for the same reason the sentence-transformers backend defers
        loading its model: constructing the embedder must stay cheap and
        side-effect free, because the factory builds one whether or not a
        request ever needs it.
        """
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
                headers={"api-key": self._api_key.get_secret_value()},
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def _url(self) -> str:
        return (
            f"{self._endpoint}/openai/deployments/{self._deployment}"
            f"/embeddings?api-version={self._api_version}"
        )

    @property
    def _host(self) -> str:
        """Hostname only — safe to log, unlike the full URL with its query."""
        return urlsplit(self._endpoint).hostname or "unknown"

    # --------------------------------------------------------------- request
    async def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        payload: dict[str, Any] = {
            "input": texts,
            # Matryoshka truncation, performed server-side. The response is
            # L2-normalised at the requested width, so the unit-length
            # invariant pgvector's cosine distance relies on still holds.
            "dimensions": self._dimensions,
        }

        response = await self._post_with_retries(payload, count=len(texts))
        return self._vectors_from(response, expected=len(texts))

    def _connection_failure(self, exc: Exception) -> str:
        """Name the layer that failed, without echoing the exception text.

        The distinction worth drawing is TLS against everything else. A
        certificate failure means the host *was* reached and the connection
        was refused on trust grounds -- a completely different thing to fix
        from a network that is down, and in a different place.

        This is written from an incident rather than from theory. An
        intercepting proxy briefly presented its own certificate authority
        and the resulting ``ConnectError`` was reported as "Could not reach
        Azure OpenAI", which sent the reader to debug DNS and routing while
        the host was reachable the whole time. The old message was true in
        the narrow sense that no request completed, and useless.

        The httpx message is still never interpolated -- it can carry the
        URL. The OpenSSL verification reason is safe to show: it comes from
        a fixed table of verify codes, not from anything the far end chose.
        """
        reason = _certificate_failure(exc)
        if reason is None:
            return f"Could not reach Azure OpenAI at {self._host}: {type(exc).__name__}."
        return (
            f"TLS certificate verification failed for {self._host}: {reason}. "
            "The host was reached, so this is a trust problem rather than a "
            "network one -- typically an intercepting proxy, VPN or antivirus "
            "presenting its own certificate authority. Trust that authority in "
            "this container (SSL_CERT_FILE) rather than disabling verification, "
            "which would expose the API key to whatever is intercepting."
        )

    async def _post_with_retries(self, payload: dict[str, Any], *, count: int) -> httpx.Response:
        """Retry only what retrying can fix.

        A 401 means the key is wrong and will still be wrong in four seconds;
        retrying it burns time and, on some plans, quota. A 429 or a 5xx is
        exactly what a retry is for. Written as an explicit loop rather than
        a `tenacity` decorator because the wait is driven by the response's
        own `Retry-After` header, and because an injectable `sleep` keeps the
        tests both deterministic and instant.
        """
        client = self._ensure_client()
        last_error: Exception | None = None

        for attempt in range(1, self._max_attempts + 1):
            try:
                response = await client.post(self._url, json=payload)
            except httpx.TimeoutException as exc:
                last_error = exc
                if attempt == self._max_attempts:
                    break
                await self._sleep(self._backoff_for(attempt))
                continue
            except httpx.HTTPError as exc:
                # Connection-level failure: DNS, TLS, refused. The message
                # from httpx never contains the key, but it can contain the
                # URL, so it is deliberately not interpolated.
                raise EmbeddingError(self._connection_failure(exc)) from exc

            if response.status_code < 400:
                return response

            self._raise_for_permanent(response)

            last_error = EmbeddingError(
                f"Azure OpenAI returned {response.status_code} from {self._host}."
            )
            if attempt == self._max_attempts:
                break

            wait = self._retry_after(response) or self._backoff_for(attempt)
            logger.warning(
                "azure_embedding_retry",
                host=self._host,
                deployment=self._deployment,
                status=response.status_code,
                attempt=attempt,
                wait_seconds=wait,
                inputs=count,
            )
            await self._sleep(wait)

        raise EmbeddingError(
            f"Azure OpenAI embeddings failed after {self._max_attempts} attempts "
            f"against {self._host}."
        ) from last_error

    def _raise_for_permanent(self, response: httpx.Response) -> None:
        """Turn the un-retryable statuses into an operator-actionable error.

        No response body is included. Azure echoes request context in error
        payloads, and the one thing that must never reach a log or an HTTP
        response is the key.
        """
        status = response.status_code
        if status in (401, 403):
            raise EmbeddingModelUnavailableError(
                f"Azure OpenAI rejected the credentials for {self._host} "
                f"(HTTP {status}). Check AZURE_OPENAI_API_KEY and that the key "
                "belongs to this resource."
            )
        if status == 404:
            raise EmbeddingModelUnavailableError(
                f"Deployment '{self._deployment}' was not found at {self._host}. "
                "AZURE_OPENAI_EMBEDDING_DEPLOYMENT must be the deployment name "
                "you chose in Azure, which is not necessarily the model name."
            )
        if 400 <= status < 500 and status != 429:
            raise EmbeddingError(
                f"Azure OpenAI rejected the embedding request with HTTP {status}. "
                "This is a request-shape problem, not a transient one; check "
                "AZURE_OPENAI_API_VERSION supports the 'dimensions' parameter."
            )

    @staticmethod
    def _retry_after(response: httpx.Response) -> float | None:
        raw = response.headers.get("retry-after")
        if not raw:
            return None
        try:
            seconds = float(raw)
        except ValueError:
            # HTTP-date form. Falling back to normal backoff is better than
            # parsing a date badly and sleeping for an unbounded time.
            return None
        if seconds <= 0:
            return None
        return min(seconds, _MAX_RETRY_AFTER_SECONDS)

    @staticmethod
    def _backoff_for(attempt: int) -> float:
        index = min(attempt, len(_BACKOFF_SECONDS)) - 1
        return _BACKOFF_SECONDS[index]

    # -------------------------------------------------------------- response
    def _vectors_from(self, response: httpx.Response, *, expected: int) -> list[list[float]]:
        try:
            body = response.json()
            rows = body["data"]
        except (ValueError, KeyError, TypeError) as exc:
            raise EmbeddingError(
                f"Azure OpenAI returned a response without embedding data from {self._host}."
            ) from exc

        if len(rows) != expected:
            raise EmbeddingError(
                f"Asked Azure OpenAI for {expected} embeddings and received {len(rows)}."
            )

        # The API documents an `index` on every row precisely because the
        # response is not guaranteed to preserve input order. Zipping blindly
        # would attach the wrong vector to the wrong chunk — a corruption
        # that is invisible until someone checks a citation by hand.
        try:
            ordered = sorted(rows, key=lambda row: int(row["index"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise EmbeddingError(
                "Azure OpenAI returned embedding rows without a usable index; "
                "input order cannot be reconstructed."
            ) from exc

        return [self._normalise(row["embedding"]) for row in ordered]

    def _normalise(self, raw: Any) -> list[float]:
        vector = [float(value) for value in raw]

        if len(vector) != self._dimensions:
            # Same reasoning as the sentence-transformers backend: the
            # pgvector column is a fixed width, so a wrong-width vector either
            # fails to insert or, if the column were rebuilt, would share an
            # index with vectors from a different space and make every
            # distance meaningless.
            raise EmbeddingError(
                f"'{self._model}' returned {len(vector)}-dimensional vectors but "
                f"EMBEDDING_DIM is {self._dimensions}. These are different vector "
                "spaces; change one to match the other and re-embed. Changing the "
                "width of the column is a migration, not a setting."
            )

        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            raise EmbeddingError("Azure OpenAI returned a zero vector, which cannot be ranked.")

        # The API already returns unit-length vectors, including after
        # `dimensions` truncation. Re-normalising is near-free and keeps the
        # invariant true by construction rather than by trusting a vendor
        # guarantee we do not control.
        if abs(norm - 1.0) < 1e-6:
            return vector
        return [value / norm for value in vector]


def _certificate_failure(exc: BaseException) -> str | None:
    """The OpenSSL verification reason, when this was a TLS trust failure.

    Walks the ``__cause__``/``__context__`` chain because the real error is
    several wrappers down: ``httpx.ConnectError`` from ``httpcore`` from
    ``ssl.SSLCertVerificationError``. Guarded against a cycle, which a
    chained re-raise can produce.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLCertVerificationError):
            # e.g. "self-signed certificate in certificate chain" -- a fixed
            # string from OpenSSL's verify table.
            #
            # Read defensively: ``verify_message`` and ``reason`` are set by
            # the ssl module when *it* raises, and are absent on an instance
            # constructed any other way. Reaching for them directly turns a
            # legible TLS error into an AttributeError, which is how this
            # function would have failed in exactly the situation it exists
            # to explain.
            return (
                getattr(current, "verify_message", None)
                or getattr(current, "reason", None)
                or "verification failed"
            )
        if isinstance(current, ssl.SSLError):
            return getattr(current, "reason", None) or "TLS handshake failed"
        current = current.__cause__ or current.__context__
    return None
