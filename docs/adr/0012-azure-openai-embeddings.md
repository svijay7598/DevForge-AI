# ADR-0012 — Azure OpenAI as a third embedding backend

**Status:** Accepted · post-Phase 4
**Amends:** [ADR-0010](0010-offline-embedding-backend.md)

## Context

[ADR-0010](0010-offline-embedding-backend.md) left the retrieval stack
semantically blind on this machine. `huggingface.co` is blocked, so the
mandated `all-mpnet-base-v2` cannot be resolved, and the only working backend
was `deterministic` — a lexical stand-in that is refused in production.

Investigation established that this is a **channel** problem, not a model
problem. Verified from this network:

| Channel | Result |
|---|---|
| `huggingface.co` | TLS connection reset, under schannel *and* OpenSSL |
| `registry.ollama.ai`, `ollama.com` | TLS connection reset |
| GitHub release assets (`objects.githubusercontent.com`) | TLS connection reset |
| Qdrant fastembed mirror | 403 on objects — retired upstream |
| PyPI, `download.pytorch.org/whl/cpu/` | reachable |
| Docker Hub `ai/` namespace | reachable (`ai/embeddinggemma` tags listed) |
| `*.api.cognitive.microsoft.com`, `login.microsoftonline.com` | reachable |

Because nearly every open-weight embedding model is distributed through
Hugging Face, swapping mpnet for bge, e5, MiniLM, gte or nomic would have
changed nothing. Only a channel change helps.

Two channels were actually open: Docker Hub (EmbeddingGemma via Docker Model
Runner, 768-d, local inference) and Azure OpenAI. Azure was chosen — the
owner has a personal subscription, it needs no local inference process, and
ADR-0010's confidentiality objection does not apply to a personal project
with no client corpus. See ADR-0010's "Revisited" section.

## Decision

A third `Embedder` implementation, `azure-openai`, calling
`text-embedding-3-small`. **Opt-in: `deterministic` remains the default** so
CI and a fresh clone still need no credentials.

### 768 dimensions, not 1536

`text-embedding-3-small` emits 1536 by default but accepts a `dimensions`
parameter (range 1–1536) implementing Matryoshka truncation server-side. We
request **768**, which matches the existing `vector(768)` column exactly: no
migration, no HNSW rebuild, no re-dimensioning, and no change to any Phase 4
code. Even truncated, it scores above the spec's `all-mpnet-base-v2` on
MTEB, so this is an upgrade on the mandated model rather than a compromise.

The API returns vectors **already L2-normalised at the requested width**, so
the unit-norm invariant that pgvector's cosine distance and our calibrated
`max_distance` both rely on still holds. We re-normalise anyway: it is
near-free, and it makes the invariant true by construction rather than by
trusting a vendor guarantee we do not control.

### `httpx`, not the `openai` SDK or `langchain-openai`

The call is a single POST. `httpx` and `tenacity` are already hard runtime
dependencies, so this adds **no new dependency** — and avoiding the SDK keeps
`app.rag.embeddings` free of any langchain import, so none of the eight
import-linter contracts needs an exception. Retries are an explicit loop
rather than a `tenacity` decorator because the wait is driven by the
response's own `Retry-After` header and because an injectable sleep keeps the
tests instant and deterministic.

### `model_id` excludes the deployment name and the endpoint

Stored identity is `azure-openai:text-embedding-3-small:768`.

This matters more than it looks. `embedding_model` is written onto every
chunk and is a `WHERE` predicate in the retrieval query, so it defines corpus
identity. Azure deployment names are chosen per resource and routinely differ
between environments; the endpoint differs always. Including either would
make two *identical* vector spaces look different and silently partition a
corpus that is in fact perfectly searchable — the same failure as pointing
`EMBEDDING_MODEL` at a local filesystem path. The **width** is included,
because 768 and 1536 genuinely are different spaces.

### Response rows are reordered by `index`

The API documents an `index` on every row precisely because response order is
not guaranteed. Zipping blindly would attach the wrong vector to the wrong
chunk — a corruption invisible until someone checks a citation by hand.

### Failures

| Status | Behaviour |
|---|---|
| 401 / 403 | **Not retried.** A wrong key is still wrong in four seconds. |
| 404 | **Not retried.** Message explains deployment name ≠ model name. |
| 400 | **Not retried.** Points at `AZURE_OPENAI_API_VERSION` — the usual cause is an api-version predating `dimensions`. |
| 429 | Retried, honouring `Retry-After`, capped at 60 s. |
| 5xx, timeout | Retried, bounded backoff. |

No response body is ever interpolated into an error or a log line: Azure
echoes request context in error payloads. Logs carry endpoint **hostname**,
deployment and status only. A test asserts the key appears in no exception
message and no log record across every failure path.

Selecting the backend without all three of endpoint, key and deployment is
refused at startup **in every environment**, not just production. There is no
safe degraded mode: falling back to another embedder would silently change
the vector space, and starting anyway merely moves the failure to the first
document ingested, far from the setting that caused it.

## Consequences

* The retrieval stack has **real semantics on this machine** for the first
  time — paraphrase and synonym matching, not just shared vocabulary.
* **This is the only backend that sends chunk text off the machine.** The
  enum docstring, `.env.example`, `SECURITY_DESIGN.md` and this ADR all say
  so, because it is the one property that distinguishes it.
* Switching an existing project needs a re-ingest. Nothing breaks silently:
  `_verify_corpus` in `app/vectorstore/pgvector.py` compares the query's
  model against the corpus's and returns a 4xx naming the fix. Today that
  means `POST /documents/{id}/reprocess` per document.
* No new Python dependency; no torch; no CUDA runtime in the image.
* Cost is not modelled here and no pricing appears in code — Phase 10's
  registry owns that.

## Intermittent corporate TLS inspection — not a block

**Resolved.** The first live call failed; a retry minutes later succeeded,
and the backend has worked since. The failure was real but transient, and the
section below is kept because the symptom will recur and the diagnosis is
what makes it recognisable rather than mysterious.

Measured against the real resource
(a `<resource>.openai.azure.com` endpoint, eastus) **during the failure**:

| Check | Result |
|---|---|
| DNS | resolves (Azure APIM gateway, `20.62.129.162`) |
| TLS with verification | `CERTIFICATE_VERIFY_FAILED: Missing Authority Key Identifier` |
| TLS **without** verification | connects normally |
| Certificate presented | `CN=*.cognitiveservices.azure.com` issued by **`CN=auth.zucisystems.com`** |
| `auth.zucisystems.com` in any Windows trust store | **not present** |

So the host is reachable and being TLS-inspected by the corporate Zscaler
proxy, whose inspection CA was never deployed to this machine's trust store.
Nothing can validate it — not OpenSSL, not schannel, not a browser.

The same issuer appears on `download-r2.pytorch.org` and
`cas-bridge.xethub.hf.co`, while `generativelanguage.googleapis.com` presents
a genuine Google certificate and is not inspected — which is precisely why
Gemini works here and Azure does not.

This is distinct from `huggingface.co`, which answers with a TCP **reset**:
a hard block that no certificate would fix.

On a later attempt the same host presented a genuine Microsoft chain
(`CN=*.cognitiveservices.azure.com` → `Microsoft TLS G2 RSA CA OCSP 02` →
`Microsoft TLS RSA Root G2` → `DigiCert Global Root G2`), verified normally,
and the call succeeded. So the proxy inspects this host only some of the
time — most likely a subset of egress nodes.

**If it recurs**, the durable fix is for IT to deploy the
`auth.zucisystems.com` root CA, a normal part of completing a TLS-inspection
rollout; the same change would fix the PyTorch and Hugging Face CDNs.
Pointing `SSL_CERT_FILE` at that root for this project alone works equally
well. Retrying is also reasonable, since the condition clears on its own.

Two things were deliberately **not** done, and should stay that way:
certificate verification was not disabled anywhere, and no CA was added to a
trust store without the owner's decision. Disabling verification would make
genuine interception undetectable — and on an intermittently inspected route
it would mean silently sending document text through whichever middlebox
happened to answer.

Note for whoever enables the CA: under TLS inspection the proxy operator can
read the plaintext, so "chunk text leaves the machine" gains a second reader
besides Azure.

The implementation was never in doubt — the failing call behaved exactly as
designed, naming the host, leaking no credential, and raising an actionable
`EmbeddingError` rather than a stack trace.

## `max_distance` = 0.73, measured

Measured by the same procedure ADR-0010 used for the deterministic backend:
the payments SRS fixture (3 pages → 4 chunks), six questions the document
answers and six it does not, recording each question's cosine distance to its
nearest chunk.

| question group | min | mean | max |
|---|---|---|---|
| answerable | 0.3766 | 0.4967 | 0.5769 |
| unanswerable | 0.8742 | 0.9279 | 0.9869 |

**The groups separate cleanly, with a gap of 0.297.** This is the headline
difference from the offline backend, whose ranges *touch* (0.79–0.92 against
0.92–1.00) because hashing collisions put unrelated vocabulary in the same
buckets. Here nothing overlaps, so the threshold is a real decision boundary
rather than a least-bad compromise.

**0.73** is the midpoint of the gap, keeping a margin of roughly 0.15 on
either side instead of hugging an edge. The previously inherited 0.75 also
fell inside the gap, so it was not wrong — but it was a guess, and it is now
a measurement.

One caveat, deliberately not smoothed over: four chunks is a small corpus. A
larger one gives an unrelated question more opportunities for a spurious near
match, which pushes the unanswerable floor down and narrows the gap. The
figures above should be re-measured on real data before being trusted at
scale. `RETRIEVAL_MAX_DISTANCE` overrides the value without a code change.

A unit test pins both the value and the two measured bounds, so changing it
requires staying inside the gap rather than merely differing.
