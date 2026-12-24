# ADR-0010 — Two embedding backends, with the offline one as the default

**Status:** Accepted · Phase 4 · **amended — see "Revisited" below and
[ADR-0012](0012-azure-openai-embeddings.md)**

## Context

The specification names `sentence-transformers/all-mpnet-base-v2` — 768
dimensions, run locally, no quota, no data leaving the network. That is the
right choice and it has not changed. What changed is that we measured
whether it could be installed on this machine before designing around it,
and it cannot:

| Host | Result |
|---|---|
| `huggingface.co`, `hf.co`, `hf-mirror.com` | connection reset, from host **and** container |
| `download.pytorch.org` (CPU wheel index) | ~~TLS intercepted~~ — **see correction below** |
| PyPI, npm | reachable |

> **Correction (2026-12-23).** The `download.pytorch.org` row was wrong. The
> bare root returns 403, which is what that conclusion was generalised from;
> the wheel index beneath it (`/whl/cpu/`) serves normally and `pip` resolves
> `torch==2.16.0+cpu` against it with a hash. The CDN it redirects to does
> present a corporate MITM certificate that OpenSSL rejects as *"Missing
> Authority Key Identifier"*, but pip 26 uses `truststore` and reads the
> Windows certificate store, where that root is present, so the install path
> works. **Only `huggingface.co` is genuinely blocked**, and only the API
> host — its weight CDN (`cas-bridge.xethub.hf.co`) is reachable.
>
> This does not change the decision. The weights still cannot be resolved
> without the API host, which is what makes the model unusable here.

So the model weights cannot be downloaded. Installing `torch` from PyPI
works, but the Linux wheel pulls **17 NVIDIA CUDA packages** — several
gigabytes — onto a CPU-only image, which is not something to put in a
default dependency set.

Three options were considered.

**Wait for the network.** Honest, and it blocks every downstream phase on a
firewall change we do not control.

**Use a hosted embedding API** (Gemini's `gemini-embedding-001` is reachable
from here). This was offered and declined, correctly: embedding a document
means sending every chunk of it to a third party, and these are confidential
requirement documents.

**Make the embedder an interface with two implementations.** Chosen.

## Decision

`app/rag/embeddings/` defines an `Embedder` protocol with two backends,
selected by `EMBEDDING_BACKEND`:

* **`sentence-transformers`** — the real thing. Code-complete, imported
  lazily, and dimension-checked against the pgvector column at load. Its
  dependencies live in `backend/requirements-embeddings.txt` rather than in
  `pyproject.toml`, because `uv` resolves every extra when it locks, and one
  extra containing `torch` would put CUDA packages into the lockfile for
  everybody.
* **`deterministic`** — `hashed-bow-v1`, the classical hashing trick:
  tokenise, blake2b each term into one of 768 buckets with a sign bit,
  weight sublinearly, L2-normalise. No model, no download, no network, same
  vector in every process. (`blake2b` rather than `hash()` because Python
  salts string hashing per process, so a `hash()`-based bucket would put the
  same word in different dimensions in the API and the worker.)

Three things keep the stand-in from being mistaken for the real model:

1. `Embedder.carries_semantics` is `False` for it, and that flag travels all
   the way to the chat screen, which says so in plain English.
2. `validate_runtime_settings` **refuses to start in production** with
   `EMBEDDING_BACKEND=deterministic`.
3. `Embedder.max_distance` is a property of the backend, not a global
   setting — see below.

## The threshold is part of the vector space

The first version had one `RETRIEVAL_MAX_DISTANCE = 0.75` for both backends.
That is correct for mpnet and catastrophic for the lexical one: measured
against the payments SRS fixture, *every* query — relevant or not — came back
above 0.79, so nothing was ever retrieved and retrieval looked broken.

Measured separation for `hashed-bow-v1`:

| | min | mean | max |
|---|---|---|---|
| questions the document answers | 0.79 | 0.86 | 0.92 |
| questions it does not | 0.92 | 0.96 | 1.00 |

Those ranges touch, because hashing 768 buckets means unrelated vocabulary
still collides. 0.93 keeps most real matches and rejects most noise, which is
the best a lexical stand-in can offer — and is exactly why it is not allowed
in production.

## Consequences

* The whole retrieval pipeline — chunking, embedding, pgvector, HNSW,
  citations, the API, the UI — is buildable and testable here and in CI with
  no credentials and no network.
* Swapping in the real model is a configuration change plus
  `pip install -r backend/requirements-embeddings.txt`. No code changes.
* **A corpus embedded by one backend cannot be searched by the other.**
  `embedding_model` is stored on every chunk and is a `WHERE` predicate at
  query time; a project embedded offline must be re-ingested before the real
  model can search it, and the API says so rather than returning nonsense.
* Until `huggingface.co` is reachable, the real backend is **code-complete
  but unexercised on this machine**. It is not claimed as tested, and the
  only test it has asserts that it fails with an actionable message rather
  than an `ImportError`.

## Revisited (2026-12-23) — the hosted option, reconsidered

This ADR rejected a hosted embedding API in one line: *"embedding a document
means sending every chunk of it to a third party, and these are confidential
requirement documents."* That reasoning was sound for the premise it was
written under, and the premise turned out to be wrong.

**DevForge AI is a personal project on a personal Azure subscription, not a
Zuci project, and the documents in it are not client material.** There is no
confidential corpus to protect, so the objection does not apply. A third
backend — Azure OpenAI `text-embedding-3-small` — is therefore added in
[ADR-0012](0012-azure-openai-embeddings.md).

Two further findings sharpened the choice:

* The blockage is a **distribution channel** problem, not a model problem.
  Essentially every open-weight embedding model resolves through Hugging
  Face, so substituting bge, e5, MiniLM, gte or nomic for mpnet changes the
  filename and nothing else. Ollama's registry, GitHub release assets and
  Qdrant's retired fastembed mirror are all blocked or gone as well.
* A hosted model needs **no weights at all**, which also removes torch and
  roughly 2.5 GB of CUDA runtime from an image that will never have a GPU.

What has **not** changed:

* `deterministic` remains the default, so CI and a fresh clone still work
  with zero credentials.
* `sentence-transformers` remains the spec-mandated backend and stays in the
  tree for when `huggingface.co` is unblocked.
* If this ever becomes a Zuci project handling client BRDs, **the original
  objection returns in full** and `azure-openai` must be reviewed again
  before it touches that corpus.
