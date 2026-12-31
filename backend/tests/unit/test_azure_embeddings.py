"""The Azure OpenAI embedding backend.

Driven entirely by ``httpx.MockTransport``: no network, no credentials, no
Azure subscription. Everything asserted here is a property the retrieval
layer depends on — request shape, input ordering, unit norm, corpus identity
— plus the failure modes an operator will actually hit.

The sleep function is injected, so the retry tests assert the *policy*
(which statuses are retried, how long the wait is, where it stops) without
any test taking a real second.
"""

from __future__ import annotations

import json
import logging
import math
import ssl
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import EmbeddingBackend, Settings
from app.rag.embeddings.azure_openai import AzureOpenAIEmbedder
from app.rag.embeddings.base import EmbeddingError, EmbeddingModelUnavailableError

pytestmark = pytest.mark.anyio

ENDPOINT = "https://devforge-test.openai.azure.com"
DEPLOYMENT = "embed-small"
KEY = "super-secret-key-do-not-leak-0123456789"
DIMENSIONS = 8


def unit_vector(seed: float, dimensions: int = DIMENSIONS) -> list[float]:
    raw = [seed + index for index in range(dimensions)]
    norm = math.sqrt(sum(value * value for value in raw))
    return [value / norm for value in raw]


def embedding_response(count: int, *, dimensions: int = DIMENSIONS, shuffle: bool = False) -> dict:
    rows = [
        {"object": "embedding", "index": index, "embedding": unit_vector(index + 1.0, dimensions)}
        for index in range(count)
    ]
    if shuffle:
        rows.reverse()
    return {"object": "list", "data": rows, "model": "text-embedding-3-small"}


class Recorder:
    """Captures every request so the test can assert on the wire format."""

    def __init__(self, handler: Any) -> None:
        self.requests: list[httpx.Request] = []
        self._handler = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._handler(request, len(self.requests))

    @property
    def bodies(self) -> list[dict]:
        return [json.loads(request.content) for request in self.requests]


def build(
    handler: Any,
    *,
    batch_size: int = 16,
    dimensions: int = DIMENSIONS,
    max_attempts: int = 3,
) -> tuple[AzureOpenAIEmbedder, Recorder, list[float]]:
    recorder = Recorder(handler)
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    embedder = AzureOpenAIEmbedder(
        endpoint=ENDPOINT,
        api_key=SecretStr(KEY),
        deployment=DEPLOYMENT,
        model="text-embedding-3-small",
        dimensions=dimensions,
        api_version="2024-10-21",
        batch_size=batch_size,
        max_attempts=max_attempts,
        transport=httpx.MockTransport(recorder),
        sleep=fake_sleep,
    )
    return embedder, recorder, slept


def ok(count_from_body: bool = True, **kwargs: Any) -> Any:
    def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
        body = json.loads(request.content)
        count = len(body["input"]) if count_from_body else 1
        return httpx.Response(200, json=embedding_response(count, **kwargs))

    return handler


# --------------------------------------------------------------- wire format
async def test_request_carries_the_deployment_dimensions_and_key() -> None:
    embedder, recorder, _ = build(ok())

    await embedder.embed_query("how long is the refund window?")

    request = recorder.requests[0]
    assert f"/openai/deployments/{DEPLOYMENT}/embeddings" in str(request.url)
    assert "api-version=2024-10-21" in str(request.url)
    assert request.headers["api-key"] == KEY

    body = recorder.bodies[0]
    assert body["input"] == ["how long is the refund window?"]
    # Without this the API returns 1536 and every insert fails on a
    # vector(768) column.
    assert body["dimensions"] == DIMENSIONS


async def test_empty_input_issues_no_request_at_all() -> None:
    """An empty document is a legitimate extraction result, and Azure
    rejects an empty `input` array."""
    embedder, recorder, _ = build(ok())

    assert await embedder.embed_documents([]) == []
    assert recorder.requests == []


async def test_documents_are_batched_by_batch_size() -> None:
    embedder, recorder, _ = build(ok(), batch_size=2)

    vectors = await embedder.embed_documents([f"chunk {n}" for n in range(5)])

    assert len(vectors) == 5
    assert [len(body["input"]) for body in recorder.bodies] == [2, 2, 1]


# ------------------------------------------------------------------ identity
def test_model_id_excludes_deployment_and_endpoint() -> None:
    """Corpus identity must survive moving between environments.

    The same model deployed under a different name in prod is the same vector
    space. Putting the deployment or endpoint in `model_id` would make the
    retrieval `WHERE embedding_model = ...` filter miss every chunk ingested
    elsewhere.
    """
    embedder, _, _ = build(ok())

    assert embedder.model_id == "azure-openai:text-embedding-3-small:8"
    assert DEPLOYMENT not in embedder.model_id
    assert "azure.com" not in embedder.model_id


def test_backend_declares_that_it_carries_semantics() -> None:
    embedder, _, _ = build(ok())

    assert embedder.carries_semantics is True
    assert embedder.dimension == DIMENSIONS


# ------------------------------------------------------------------- vectors
async def test_vectors_are_unit_length() -> None:
    """pgvector's cosine distance and the calibrated `max_distance` both
    assume unit norm."""
    embedder, _, _ = build(ok())

    vectors = await embedder.embed_documents(["a", "b", "c"])

    for vector in vectors:
        assert math.sqrt(sum(value * value for value in vector)) == pytest.approx(1.0, abs=1e-9)


async def test_a_non_normalised_response_is_normalised() -> None:
    def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
        rows = [{"index": 0, "embedding": [3.0, 4.0] + [0.0] * (DIMENSIONS - 2)}]
        return httpx.Response(200, json={"data": rows})

    embedder, _, _ = build(handler)

    vector = await embedder.embed_query("x")

    assert math.sqrt(sum(value * value for value in vector)) == pytest.approx(1.0, abs=1e-9)
    assert vector[0] == pytest.approx(0.6)


async def test_rows_are_reordered_by_index() -> None:
    """The API documents an `index` because response order is not guaranteed.

    Zipping blindly would attach the wrong vector to the wrong chunk —
    corruption that stays invisible until somebody checks a citation by hand.
    """
    embedder, _, _ = build(ok(shuffle=True), batch_size=4)

    vectors = await embedder.embed_documents(["a", "b", "c"])

    assert vectors == [unit_vector(1.0), unit_vector(2.0), unit_vector(3.0)]


async def test_a_wrong_width_response_names_the_migration() -> None:
    embedder, _, _ = build(ok(dimensions=DIMENSIONS + 1))

    with pytest.raises(EmbeddingError, match="migration"):
        await embedder.embed_query("x")


async def test_a_short_response_is_an_error_not_a_silent_truncation() -> None:
    def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
        return httpx.Response(200, json=embedding_response(1))

    embedder, _, _ = build(handler, batch_size=4)

    with pytest.raises(EmbeddingError, match="received 1"):
        await embedder.embed_documents(["a", "b", "c"])


async def test_a_zero_vector_is_rejected() -> None:
    def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.0] * DIMENSIONS}]})

    embedder, _, _ = build(handler)

    with pytest.raises(EmbeddingError, match="zero vector"):
        await embedder.embed_query("x")


# ------------------------------------------------------------------ failures
async def test_bad_credentials_are_not_retried_and_say_what_to_fix() -> None:
    def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "Access denied"}})

    embedder, recorder, slept = build(handler)

    with pytest.raises(EmbeddingModelUnavailableError, match="AZURE_OPENAI_API_KEY"):
        await embedder.embed_query("x")

    # Retrying a wrong key wastes time and, on some plans, quota.
    assert len(recorder.requests) == 1
    assert slept == []


async def test_a_missing_deployment_explains_the_difference_from_a_model_name() -> None:
    def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
        return httpx.Response(404, json={"error": {"message": "not found"}})

    embedder, _, _ = build(handler)

    with pytest.raises(EmbeddingModelUnavailableError, match="deployment name"):
        await embedder.embed_query("x")


async def test_rate_limit_is_retried_and_honours_retry_after() -> None:
    def handler(request: httpx.Request, attempt: int) -> httpx.Response:
        if attempt == 1:
            return httpx.Response(429, headers={"retry-after": "7"})
        body = json.loads(request.content)
        return httpx.Response(200, json=embedding_response(len(body["input"])))

    embedder, recorder, slept = build(handler)

    vector = await embedder.embed_query("x")

    assert len(vector) == DIMENSIONS
    assert len(recorder.requests) == 2
    assert slept == [7.0]


async def test_an_absurd_retry_after_is_capped() -> None:
    """One hostile or mistaken header must not park an ingestion job."""

    def handler(request: httpx.Request, attempt: int) -> httpx.Response:
        if attempt == 1:
            return httpx.Response(429, headers={"retry-after": "86400"})
        return httpx.Response(200, json=embedding_response(1))

    embedder, _, slept = build(handler)

    await embedder.embed_query("x")

    assert slept == [60.0]


async def test_persistent_rate_limiting_eventually_fails() -> None:
    def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
        return httpx.Response(429)

    embedder, recorder, slept = build(handler, max_attempts=3)

    with pytest.raises(EmbeddingError, match="after 3 attempts"):
        await embedder.embed_query("x")

    assert len(recorder.requests) == 3
    assert len(slept) == 2


async def test_server_errors_are_retried() -> None:
    def handler(request: httpx.Request, attempt: int) -> httpx.Response:
        if attempt < 3:
            return httpx.Response(503)
        return httpx.Response(200, json=embedding_response(1))

    embedder, recorder, _ = build(handler)

    await embedder.embed_query("x")

    assert len(recorder.requests) == 3


async def test_a_bad_request_points_at_the_api_version() -> None:
    """400 usually means this api-version predates `dimensions`."""

    def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "unknown parameter"}})

    embedder, recorder, _ = build(handler)

    with pytest.raises(EmbeddingError, match="AZURE_OPENAI_API_VERSION"):
        await embedder.embed_query("x")

    assert len(recorder.requests) == 1


async def test_a_connection_failure_names_the_host_not_the_url() -> None:
    def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
        raise httpx.ConnectError("nope")

    embedder, _, _ = build(handler)

    with pytest.raises(EmbeddingError, match="devforge-test.openai.azure.com"):
        await embedder.embed_query("x")


async def test_a_response_without_data_is_an_error() -> None:
    def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
        return httpx.Response(200, json={"object": "list"})

    embedder, _, _ = build(handler)

    with pytest.raises(EmbeddingError, match="without embedding data"):
        await embedder.embed_query("x")


async def test_timeouts_are_retried_then_surface() -> None:
    """A timeout is transient by definition, so it is worth retrying —
    but not forever, or an ingestion job hangs on a dead endpoint."""
    attempts = 0

    def handler(request: httpx.Request, attempt: int) -> httpx.Response:
        nonlocal attempts
        attempts = attempt
        raise httpx.ReadTimeout("too slow")

    embedder, _, slept = build(handler, max_attempts=3)

    with pytest.raises(EmbeddingError, match="after 3 attempts"):
        await embedder.embed_query("x")

    assert attempts == 3
    assert slept == [1.0, 4.0]


async def test_a_timeout_that_clears_is_not_an_error() -> None:
    def handler(request: httpx.Request, attempt: int) -> httpx.Response:
        if attempt == 1:
            raise httpx.ReadTimeout("too slow")
        return httpx.Response(200, json=embedding_response(1))

    embedder, _, _ = build(handler)

    assert len(await embedder.embed_query("x")) == DIMENSIONS


async def test_an_unparseable_retry_after_falls_back_to_backoff() -> None:
    """`Retry-After` may be an HTTP-date. Guessing at one badly could sleep
    for an unbounded time, so normal backoff is the safer reading."""

    def handler(request: httpx.Request, attempt: int) -> httpx.Response:
        if attempt == 1:
            return httpx.Response(429, headers={"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"})
        return httpx.Response(200, json=embedding_response(1))

    embedder, _, slept = build(handler)

    await embedder.embed_query("x")

    assert slept == [1.0]


async def test_a_non_positive_retry_after_falls_back_to_backoff() -> None:
    def handler(request: httpx.Request, attempt: int) -> httpx.Response:
        if attempt == 1:
            return httpx.Response(429, headers={"retry-after": "0"})
        return httpx.Response(200, json=embedding_response(1))

    embedder, _, slept = build(handler)

    await embedder.embed_query("x")

    assert slept == [1.0]


async def test_rows_without_an_index_are_refused() -> None:
    """Rather than fall back to response order.

    Guessing here would attach vectors to the wrong chunks, and the result
    reads as a working system with subtly wrong citations.
    """

    def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
        rows = [{"embedding": unit_vector(1.0)}, {"embedding": unit_vector(2.0)}]
        return httpx.Response(200, json={"data": rows})

    embedder, _, _ = build(handler)

    with pytest.raises(EmbeddingError, match="without a usable index"):
        await embedder.embed_documents(["a", "b"])


async def test_the_client_is_reused_and_closable() -> None:
    embedder, _, _ = build(ok())

    await embedder.embed_query("first")
    client = embedder._ensure_client()
    await embedder.embed_query("second")

    assert embedder._ensure_client() is client

    await embedder.aclose()
    assert embedder._client is None


def test_the_distance_threshold_sits_inside_the_measured_gap() -> None:
    """Measured on the payments SRS fixture: answerable questions land at
    0.3766-0.5769, unanswerable ones at 0.8742-0.9869. Pinning the bounds as
    well as the value means a future edit has to stay defensible rather than
    merely differ. See ADR-0012."""
    embedder, _, _ = build(ok())

    worst_answerable = 0.5769
    best_unanswerable = 0.8742

    assert embedder.max_distance == 0.73
    assert worst_answerable < embedder.max_distance < best_unanswerable


# ------------------------------------------------------------------ secrecy
async def test_the_api_key_never_reaches_an_error_message_or_a_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A standing project constraint, asserted rather than assumed.

    Every failure path is exercised, because the leak that matters is the one
    on the path nobody looked at.
    """
    statuses = [401, 404, 400, 429, 503]
    messages: list[str] = []

    for status in statuses:

        def handler(request: httpx.Request, _attempt: int, code: int = status) -> httpx.Response:
            return httpx.Response(code, json={"error": {"message": f"key was {KEY}"}})

        embedder, _, _ = build(handler, max_attempts=2)

        with caplog.at_level(logging.DEBUG), pytest.raises(EmbeddingError) as excinfo:
            await embedder.embed_query("x")
        messages.append(str(excinfo.value))

    for message in messages:
        assert KEY not in message

    assert KEY not in caplog.text


# ------------------------------------------------------------------ factory
def test_the_factory_builds_the_azure_backend() -> None:
    embedder = build_azure_settings_embedder()

    assert isinstance(embedder, AzureOpenAIEmbedder)
    assert embedder.model_id == "azure-openai:text-embedding-3-small:768"


def build_azure_settings_embedder() -> Any:
    from app.rag.embeddings.factory import build_embedder

    return build_embedder(
        Settings(
            _env_file=None,
            embedding_backend=EmbeddingBackend.AZURE_OPENAI,
            azure_openai_endpoint=ENDPOINT,
            azure_openai_api_key=SecretStr(KEY),
            azure_openai_embedding_deployment=DEPLOYMENT,
        )
    )


def test_constructing_without_credentials_is_refused() -> None:
    with pytest.raises(EmbeddingModelUnavailableError, match="AZURE_OPENAI_ENDPOINT"):
        AzureOpenAIEmbedder(
            endpoint="",
            api_key=SecretStr(""),
            deployment="",
            model="text-embedding-3-small",
            dimensions=768,
            api_version="2024-10-21",
        )


class TestTlsFailuresAreNamedAsSuch:
    """A certificate failure must not be reported as "could not reach".

    Written from an incident. An intercepting proxy briefly presented its
    own certificate authority; the resulting ``ConnectError`` was reported
    as *"Could not reach Azure OpenAI"*, which sent the reader to debug DNS
    and routing while the host was reachable throughout. The old message was
    true only in the narrow sense that no request completed.
    """

    @staticmethod
    def _intercepted() -> httpx.ConnectError:
        """The exact chain the incident produced, wrappers and all."""
        verify = ssl.SSLCertVerificationError(
            1,
            "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: "
            "self-signed certificate in certificate chain (_ssl.c:1035)",
        )
        verify.verify_message = "self-signed certificate in certificate chain"
        error = httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] ...")
        error.__cause__ = verify
        return error

    async def test_it_says_the_certificate_failed_to_verify(self) -> None:
        def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
            raise TestTlsFailuresAreNamedAsSuch._intercepted()

        embedder, _, _ = build(handler)

        with pytest.raises(EmbeddingError) as caught:
            await embedder.embed_query("x")

        message = str(caught.value)
        assert "certificate verification failed" in message.lower()
        assert "self-signed certificate in certificate chain" in message
        # The claim that sends a reader to the right layer.
        assert "host was reached" in message

    async def test_it_does_not_claim_the_host_was_unreachable(self) -> None:
        def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
            raise TestTlsFailuresAreNamedAsSuch._intercepted()

        embedder, _, _ = build(handler)

        with pytest.raises(EmbeddingError) as caught:
            await embedder.embed_query("x")

        assert "Could not reach" not in str(caught.value)

    async def test_it_steers_away_from_disabling_verification(self) -> None:
        """Turning verification off would hand the key to the interceptor."""

        def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
            raise TestTlsFailuresAreNamedAsSuch._intercepted()

        embedder, _, _ = build(handler)

        with pytest.raises(EmbeddingError) as caught:
            await embedder.embed_query("x")

        message = str(caught.value)
        assert "SSL_CERT_FILE" in message
        assert "expose the API key" in message

    async def test_an_ordinary_connection_failure_still_reads_as_one(self) -> None:
        """The change is a new branch, not a new message for everything."""

        def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        embedder, _, _ = build(handler)

        with pytest.raises(EmbeddingError) as caught:
            await embedder.embed_query("x")

        message = str(caught.value)
        assert "Could not reach Azure OpenAI" in message
        assert "certificate" not in message.lower()

    async def test_a_tls_error_that_is_not_a_verification_failure(self) -> None:
        error = httpx.ConnectError("tls")
        error.__cause__ = ssl.SSLError(1, "WRONG_VERSION_NUMBER")

        def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
            raise error

        embedder, _, _ = build(handler)

        with pytest.raises(EmbeddingError) as caught:
            await embedder.embed_query("x")

        assert "TLS" in str(caught.value)

    async def test_the_host_is_still_named_and_the_url_still_is_not(self) -> None:
        """The containment the original message had must survive the rewrite."""

        def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
            raise TestTlsFailuresAreNamedAsSuch._intercepted()

        embedder, _, _ = build(handler)

        with pytest.raises(EmbeddingError) as caught:
            await embedder.embed_query("x")

        message = str(caught.value)
        assert "devforge-test.openai.azure.com" in message
        assert "/openai/deployments/" not in message
        assert KEY not in message

    async def test_a_cycle_in_the_exception_chain_terminates(self) -> None:
        """A chained re-raise can make __context__ point back. Do not hang."""
        first = httpx.ConnectError("a")
        second = httpx.ConnectError("b")
        first.__context__ = second
        second.__context__ = first

        def handler(request: httpx.Request, _attempt: int) -> httpx.Response:
            raise first

        embedder, _, _ = build(handler)

        with pytest.raises(EmbeddingError):
            await embedder.embed_query("x")
