# Implementation Plan

Living roadmap. Each phase is a review checkpoint: it ends with something that
runs, is tested, and is honestly described.

## Status

| Phase | Scope | State |
|---|---|---|
| 0 | Architecture and documentation | **Done** |
| 1 | Foundation | **Done** |
| 2 | Authentication and project management | **Done** |
| 3 | Document management | **Done** |
| 4 | Traditional RAG — *first end-to-end milestone* | **Done** |
| 5 | Agentic RAG | Not started |
| 6 | Requirement intelligence | Not started |
| 7 | Multi-agent orchestration | Not started |
| 8 | Software design generation | Not started |
| 9 | Code generation | Not started |
| 10 | Multi-LLM and MCP | Not started |
| 11 | Production readiness | Not started |

## Phase 1 — delivered

- Monorepo, git initialised with `.gitignore` as the first commit.
- FastAPI app: settings, structured logging with correlation ids, RFC 7807
  errors, async SQLAlchemy, Redis, liveness and readiness probes.
- Angular 22: standalone, signals, **zoneless**, lazy routes, typed API façade,
  functional interceptors, light/dark theming, live health dashboard.
- Postgres 17 + pgvector + Redis + API + worker + web, all healthy under
  Docker Compose.
- taskiq worker with a verified Redis round-trip.
- Alembic with a drift check; migration `0001` installs pgvector.
- Four `import-linter` contracts enforced in CI.
- 49 backend tests, 18 frontend tests, ruff, mypy, eslint, gitleaks, bandit.

## Phase 2 — delivered

JWT access/refresh, RBAC, organisation and project tenancy, project CRUD and
settings, Angular guards and project screens.

**The stated risk, and how it was discharged.** Tenant isolation belongs in
the repository layer; a route guard is a UX affordance, not a security
control. `TenantScopedRepository.scoped()` pins `organization_id` before any
other filter, and `get()` is overridden so that `session.get()` — which would
bypass the filter entirely — cannot be reached by accident. Thirteen
integration tests in `tests/integration/test_tenant_isolation.py` drive real
HTTP across two real organisations to prove it from the outside.

### What shipped

- **Backend.** `argon2id` password hashing; access tokens signed HS256 with an
  algorithm allow-list; refresh-token **rotation with family revocation**,
  stored only as SHA-256 hashes. `AuthContext` is rebuilt per request from a
  live membership lookup, never from the role baked into the token.
  Organisation and project role matrices live in code, not database rows, so
  a role gaining a permission is a reviewable diff.
- **Migration `0002`** — organisations, users, organisation members, refresh
  tokens, projects, project members, project settings, audit log.
- **Frontend.** `AuthService` on signals, login and register screens, route
  guards, a token interceptor with single-flight refresh-and-retry, the
  projects feature (list, create, edit, detail, archive), and a dashboard
  showing real counters from `GET /api/v1/projects/stats`.

### Status codes, chosen deliberately

| Situation | Status | Why |
|---|---|---|
| Another tenant's project | **404** | A 403 would confirm the id names something real. |
| An organisation you are not in | **403** | The caller supplied the id, so there is nothing to conceal, and a 404 would be a misleading "no such organisation". |
| Wrong password / unknown email | **401, identical body** | Distinguishing them is a free account-enumeration oracle. |
| Replayed refresh token | **401, whole family revoked** | Reuse means the token leaked. |

### Decisions recorded

- [ADR-0007](adr/0007-refresh-token-rotation-and-storage.md) — token storage
  and rotation, including why the access token never touches disk.
- [ADR-0008](adr/0008-tenant-isolation-in-the-repository-layer.md) — why
  isolation is a repository concern.

### Verified

169 backend tests (93% coverage, gate 70%) · 52 frontend tests · ruff, mypy,
eslint clean · 4/4 import contracts kept · zero migration drift · all five
containers healthy · end-to-end register → project → archive, tenant
isolation and refresh-family revocation exercised over real HTTP.

## Phase 3 — delivered

Upload with extension *and* magic-byte validation, a streamed size cap,
PyMuPDF and python-docx extraction, background processing jobs, and live
status over server-sent events.

**The stated risk, and how it was discharged.** The risk was page-number
fidelity: every citation from Phase 4 onwards inherits it, and a page number
that is quietly wrong is worse than no page number at all. The answer is not
to make the numbers better — a DOCX genuinely has no pages — but to make
the system say how much each number can be trusted. `PaginationFidelity` is
`exact` for PDF, `approximate` for DOCX, `none` for text, and it travels
with the pages through the API into the UI, which renders “Page 3”,
“Page ~3” and “Section 3” accordingly. Verified against real generated
fixture files rather than mocks — a mocked PyMuPDF would prove nothing about
page numbering. See [ADR-0009](adr/0009-page-fidelity-and-document-extraction.md).

### What shipped

- **Upload validation** (`app/services/upload_validation.py`,
  `app/utils/file_types.py`). Extension allow-list, then magic-byte sniffing,
  then agreement between the two. The client's declared `Content-Type` is
  never consulted; what we store is what we detected. Filenames are
  sanitised for display only — the storage key is generated, so there is no
  path for `../` to traverse.
- **Streamed storage** (`app/storage/`). The size cap is enforced while
  writing, not after the body is resident, and a partial file is removed on
  abort, size overrun or client disconnect alike.
- **Extraction** (`app/rag/extraction/`). Pure functions over bytes — no
  database, no network, no LLM — so they test against real files. Blank PDF
  pages are kept so numbering never shifts; an encrypted PDF is refused
  distinctly because that is the one failure a user can fix; a scan is a
  success with `has_text_layer = false`, not a failure.
- **Migration `0003`** — `documents`, `document_pages`,
  `document_processing_jobs`.
- **Worker** (`app/workers/document_tasks.py`). Extraction runs off the
  request: a 400-page PDF should not hold a connection open, and parsing
  hostile input belongs somewhere that is not also serving every other
  tenant. A parser error never reaches the user — it can quote the bytes it
  choked on, and those bytes are confidential.
- **API** — upload, list, detail, pages, download, reclassify, delete,
  reprocess, stats, and an SSE status stream.
- **Frontend** — drag-and-drop upload, a document list that updates itself
  over SSE, a page viewer that states its fidelity, download, retry and
  delete.

### Decisions recorded

- [ADR-0009](adr/0009-page-fidelity-and-document-extraction.md) — page
  numbers carry a stated fidelity; PyMuPDF pinned below 2.x.

### What this phase does **not** include

- **No versioning.** The Phase 0 sketch promised `document_versions`. What
  shipped instead is a duplicate-content constraint: re-uploading identical
  bytes to a project is a 409, and a changed document is a new upload. A
  version chain is worth building when something downstream needs to answer
  “which version did this requirement come from” — that is Phase 6, and it
  will want to link versions to requirements rather than merely store them.
- **No OCR.** A scanned PDF is marked `has_text_layer = false` and says so.
  The flag is the signal a later OCR step would trigger on.
- **No antivirus scan.** Noted in `SECURITY_DESIGN.md` §7 as an accepted gap
  with its mitigations — files are never executed, never served inline, and
  never written under a client-supplied name.

### Verified

307 backend tests (94.9% coverage, gate 70%) · 95 frontend tests · ruff,
mypy, eslint clean · 6/6 import contracts kept · zero migration drift ·
extraction asserted against real PDF and DOCX fixtures including a blank
middle page, an encrypted file and a scan with no text layer.

## Phase 4 — delivered · first milestone

Chunking with page spans, a pluggable embedding layer, pgvector with an HNSW
index, metadata-filtered similarity search, a RAG API, and an Angular chat
whose citations name the document and the page — with the fidelity of that
page number stated, as Phase 3 promised.

Also ships the **minimal `llm/` facade** — `get_chat_model(role)`, the mock
provider, and `llm_usage` writes — so Phases 5–9 are not written against an
interface that Phase 10 replaces.

**The stated risk, and how it was discharged.** The risk was that the project
filter might be applied *after* similarity rather than before it. A
post-filter on the global top-k is wrong twice over: it reads another
tenant's text into the process, and it silently returns fewer than *k*
results — sometimes zero — whenever a neighbouring project happens to hold
more similar text. Neither failure is visible from outside, which is what
makes it worth pinning down in code rather than in a convention.

`PgVectorStore.search` puts `organization_id`, `project_id` and
`embedding_model` in the `WHERE` clause of the same statement as the
`ORDER BY ... <=>`, and two integration tests assert the consequence
directly: a rival organisation and a sibling project both retrieve **zero**
chunks from a corpus that would otherwise be their nearest neighbour.
Contract **C7** keeps the vector store below the service layer so the rule
lives in one small module instead of in every caller's habits.

Postgres still has to be told to honour that filter efficiently — an HNSW
scan walks in distance order and applies the filter to what it yields, so a
selective filter can exhaust the candidate list before *k* rows survive.
`hnsw.iterative_scan` (pgvector ≥ 0.8) resumes the scan instead of giving
up. Correctness never depended on it; recall does.

### What shipped

- **Chunking** (`app/rag/chunking/`). Character windows with overlap that
  break at natural boundaries, never start mid-word, and carry the page
  range they span. A document shorter than the minimum is still indexed —
  applying the minimum to the whole document would make short files
  permanently unsearchable. See [ADR-0011](adr/0011-character-chunking-with-page-spans.md).
- **Embeddings** (`app/rag/embeddings/`). An `Embedder` protocol with three
  backends: the specified `all-mpnet-base-v2`, a deterministic lexical
  stand-in for offline and CI use, and Azure OpenAI
  `text-embedding-3-small` at 768 dimensions. The stand-in reports
  `carries_semantics = false` all the way to the chat screen, production
  refuses to start on it, and each backend owns its own distance threshold.
  See [ADR-0010](adr/0010-offline-embedding-backend.md) and
  [ADR-0012](adr/0012-azure-openai-embeddings.md).
- **Migration `0004`** — `document_chunks` (with the hand-written HNSW index,
  `m = 16`, `ef_construction = 64`, `vector_cosine_ops`), `rag_conversations`,
  `rag_messages`, `rag_citations`, `llm_usage`, plus indexing state on
  `documents`.
- **Vector store** (`app/vectorstore/`). Tenant-pre-filtered similarity
  search, per-transaction `SET LOCAL` scan tuning, and a refusal to search a
  corpus embedded by a different model — cosine distance between two vector
  spaces is a real number with no meaning.
- **LLM facade** (`app/llm/`). Role-based selection with **no model ID in
  Python** (ADR-0004), a deterministic mock provider that is the default, a
  usage collector that records failures as well as successes, and a project
  opt-in before any live provider is reached.
- **Ingestion** (`app/services/ingestion_service.py`) running in the same
  transaction as extraction, replacing a document's chunks rather than
  appending to them.
- **RAG service and API** — ask, conversations, index status. Authorisation
  and persistence in the service; the model call behind an injected
  interface, because contract **C3** forbids the service layer from
  importing `app.llm` at all. That is what lets every isolation, RBAC and
  citation test run with no credentials and no network.
- **Frontend** — a project-scoped chat with conversation history, citations
  rendering document, page and fidelity, and honest labels for
  "not enough evidence", "uncited answer" and "offline embedding backend".

### Decisions recorded

- [ADR-0010](adr/0010-offline-embedding-backend.md) — two embedding backends,
  with the offline one as the default; why torch is not in `pyproject.toml`.
  Amended afterwards: `download.pytorch.org` turned out to be reachable, and
  the hosted-API option was reconsidered.
- [ADR-0011](adr/0011-character-chunking-with-page-spans.md) — character
  windows that remember which pages they crossed.
- [ADR-0012](adr/0012-azure-openai-embeddings.md) — Azure OpenAI as a third
  embedding backend, added after Phase 4 closed; 768 via the `dimensions`
  parameter so no migration was needed.

### What this phase does **not** include

- **No hybrid search, no reranking, no query rewriting.** Phase 5.
- **No streaming answers.** A question returns one response. Streaming is
  worth adding when answers get long enough to wait for, which is Phase 5's
  multi-step retrieval rather than this one's single call.
- **No cost figures.** `llm_usage.cost_usd` is written as NULL, not zero: a
  zero would read as "this call was free" rather than "we have not priced it
  yet". Pricing resolves from the model registry in Phase 10.
- **The `sentence-transformers` backend is code-complete but unexercised
  here.** `huggingface.co` is blocked from this machine (ADR-0010). The
  offline backend is what every number below was measured with. A third
  backend, `azure-openai`, was added after this phase closed and needs no
  model download — [ADR-0012](adr/0012-azure-openai-embeddings.md) — and has
  since been verified live, with its distance threshold measured at 0.73
  against the same fixture.

### Verified

399 backend tests, 94.3% coverage (gate 70%) · 115 frontend tests ·
ruff, ruff-format, mypy, eslint clean · **8/8 import contracts kept** (C7 and
C8 added this phase) · zero migration drift, with the `0004` down/up round
trip exercised · bandit 0 medium/high · gitleaks clean across all trackable
source.

The milestone was asserted twice: in an integration test, and by hand against
the running Docker stack — register, create a project, upload the payments SRS
PDF, wait for the worker, ask *"How long is the refund window?"*. The answer
came back **"REQ-010 The refund window shall be thirty calendar days from the
date of delivery…"**, cited to `srs_payments.pdf`, **pp. 1-2**, fidelity
`exact`, with the cosine distance shown. The page *range* rather than a
single page is the honest answer: that chunk genuinely crosses the boundary,
and saying "page 2" would send a reader hunting for a sentence that starts on
page 1.

A second organisation asking the same question in its own project retrieved
**zero** chunks, and asking it against the first organisation's project id
returned **404** — the stated risk, discharged against a live stack rather
than only in a test.

A headless-browser walkthrough of the rebuilt stack covered the same path
through the UI — register, create a project, upload, wait for processing, ask,
read the citation, ask something the documents do not answer — in eighteen
assertions with **zero console errors**.

## Phase 5a — retrieval quality · delivered

Hybrid search (vector + Postgres full text + trigram), Reciprocal Rank
Fusion, retrieval-quality grading, corpus-derived query reformulation with a
bounded retry, an opt-in LLM reranker, and insufficient-evidence detection
that explains itself.

Everything on the default path is deterministic. No model call was added:
`retrieval_llm_rerank` is false by default, so CI and a fresh clone still run
with zero credentials.

- [ADR-0013](adr/0013-rank-fusion-over-hybrid-retrieval-arms.md) — why rank
  fusion rather than weighted scores, and what it cost.

### What the user sees

The chat UI now says what retrieval did: each citation carries the arms that
found it (`meaning`, `keyword`, `near-spelling`), a reformulated question
shows the query that actually ran, and a refusal carries a reason instead of
a bare "insufficient evidence" — the Phase 4 complaint this phase exists to
answer.

### What this phase does **not** include

- **No query classification and no retrieval routing.** Phase 5b. This is
  the gap behind the known tie below.
- **No citation validation.** Verifying that a claim is actually supported by
  the passage it cites is Phase 5b.
- **No streaming answers.** Still one response per question.

### Known, measured, carried forward

- **Rank fusion ties on a symmetric disagreement.** Asked *"What does REQ-010
  say?"*, the keyword arm ranks the right chunk first and the vector arm
  ranks it third; both candidates score `1/61 + 1/63` exactly and the tie
  breaks on chunk UUID. Both are cited, so no evidence is lost, but which one
  a model reads first is luck. Weighting arms by query shape is routing. **Closed
  in Phase 5b** — measured below.
- **`ListQueueBroker` still has no acknowledgement**, so a worker death can
  still strand a document at `pending`, and nothing alerts on
  `stalled_documents`. Phase 5 improved retrieval; it did not touch that.

### Verified

542 backend tests, 95.07% coverage (gate 70%) · 135 frontend tests ·
ruff, ruff-format, mypy, eslint clean · **9/9 import contracts kept** (C9,
retrieval is a leaf, added this phase) · `0005` down/up round trip exercised
with `alembic check` reporting no drift · gitleaks clean.

Driven in a headless browser against the rebuilt stack: register, create a
project, upload the payments SRS, wait for indexing, then ask. *"How long is
the **refnud** window?"* — a misspelling full text cannot match at all — came
back **"REQ-010 The refund window shall be thirty calendar days…"**, cited to
`srs_payments.pdf` pp. 1-2, with that citation marked as found by all three
arms at once. Nine assertions, **zero console errors, zero failed requests**.

The three arms agreeing is also what graded the result sufficient on the
first attempt, so reformulation never ran for it. That is the better outcome
rather than a missing feature — the retry exists for when fusion is not
enough, and it is covered by tests rather than by this walkthrough.

A second organisation retrieved **zero** from full text, from trigram, and
from the vocabulary scan reformulation reads — the stated risk of this phase,
discharged on all three new SQL paths.

## Phase 5b — query routing and citation validation · delivered

Deterministic query classification, retrieval routing by arm weighting, and
citation support validation with an opt-in model check.

Everything on the default path stays deterministic. No model call was added:
`citation_llm_validation` is false by default, so CI and a fresh clone still
run with zero credentials, and classification is pure string shape with no
provider involved at all.

- [ADR-0013](adr/0013-rank-fusion-over-hybrid-retrieval-arms.md) — amended
  with the fusion tie's resolution and the measurement behind the weight.
- [ADR-0014](adr/0014-citation-support-is-checked.md) — why a citation is
  now checked rather than assumed, and why the check abstains.

### The tie, closed

Re-measured on the live stack, Azure embeddings, same corpus and question:

| | REQ-010 chunk | the other candidate | outcome |
|---|---|---|---|
| Phase 5a, unweighted | 0.03227 | 0.03227 | tie, UUID decides — the wrong chunk won |
| Phase 5b, keyword × 1.5 | **0.04046** | 0.04020 | the right chunk wins |

The live answer now cites *"REQ-010 The refund window shall be thirty calendar
days…"* **first**. Before this phase it led with the TLS requirement.

A `conceptual` question passes no weights at all, so the unrouted path is
byte-identical to Phase 5a — pinned by a test rather than asserted.

### What the user sees

A citation whose claim the passage does not support carries a warn chip and a
one-line reason. A correct answer carries neither, which is the harder half:
the check abstains into `unchecked` wherever it is unsure, because a false
alarm on a correct answer costs more than a missed one.

### What this phase does **not** include

- **No streaming answers.** Still one response per question. It restructures
  how a turn is persisted and shares nothing with this phase's work.
- **No tool-using retrieval.**
- **No pricing.** Phase 10's registry owns cost.

### Known, measured, carried forward

- **Term overlap cannot tell a claim from its negation.** *"shall be queued
  for manual review"* and *"shall **not** be queued for manual review"* share
  every content term. The opt-in model validator exists for that class and is
  off by default, so the default configuration does not catch it.
- **The validation corpus is small** — four chunks, two answers, fifteen
  pairs. Enough to show the number gate catching the 0.500 boundary case it
  was built for; not enough to tune a threshold finely.
- **`ListQueueBroker` still has no acknowledgement**, so a worker death can
  still strand a document at `pending`, and nothing alerts on
  `stalled_documents`. Unchanged since Phase 3.

### Verified

617 backend tests, 95.18% coverage (gate 70%) · 142 frontend tests · ruff,
ruff-format, mypy, eslint clean · **10/10 import contracts kept** (C10,
citation validation is a leaf, added this phase) · `0006` up/down/up round
trip with `alembic check` reporting no drift · gitleaks clean across
`backend/app`, `backend/tests`, `backend/migrations`, `frontend/src` and
`docs`.

Driven in a headless browser against the rebuilt stack, ten assertions
with **zero console errors and zero failed requests**. Read back from the
database, the REQ-010 turn carries `query_class = lexical` and
`retrieval_strategy = hybrid-rrf+lexical`, and both of its citations are
recorded `supported` with no warn chip — the absence of a false alarm on a
correct answer being the result, not the non-result.

## Phase 5c — the pipeline, visible · delivered

An owner-only **RAG Pipeline** page: the configured pipeline end to end, the
chunks a document was actually split into, and a probe that runs real
retrieval and shows each arm's ranking and the fused arithmetic.

It exists because the same throwaway script had been written three times —
`probe_arms.py`, `probe_test_arms.py`, `probe_routing.py` — each one
re-running the arms by hand to answer *"why did it cite that?"*. The
measurement that settled ADR-0013 came out of one of them.

- [ADR-0015](adr/0015-owner-only-retrieval-diagnostics.md) — why owner-only,
  why an allowlist, and why the probe shares the pipeline's code path.

### The ADR-0013 measurement, now in the product

Driven live against Azure embeddings, *"What does REQ-010 say?"* renders:

```
1  #1 · srs_payments.pdf  0.04046  meaning #3, keyword #1
2  #3 · srs_payments.pdf  0.04020  meaning #1, keyword #3
3  #2 · srs_payments.pdf  0.03982  meaning #4, keyword #2
4  #0 · srs_payments.pdf  0.03957  meaning #2, keyword #4
```

The same numbers Phase 5b measured through a container shell. The chunk
inspector shows that corpus split into four windows with **measured**
overlaps of 149, 148 and 142 characters against a configured maximum of
150 — the splitter preferring a real break point, shown rather than claimed.

### What the user sees

Only an owner sees anything: the nav item is hidden, the route redirects,
and all three endpoints return 403 — verified on the live stack with a
seeded administrator, who keeps `rag:read` and `rag:query` throughout.

### It found a bug on its first run

The page reported the embedding model as
`sentence-transformers/all-mpnet-base-v2` while the corpus was really
embedded by `azure-openai:text-embedding-3-small:768`: the snapshot read the
*setting*, and the Azure backend names its own model and ignores it. A page
built to prevent that class of mistake made it. It now asks the embedder
what it is, carries the setting beside it, and says **"setting ignored"**
when they differ.

### What this phase does **not** include

- **No configuration editing.** The page reads. A screen that both explains
  and changes the pipeline makes every explanation on it a moving target.
- **No streaming answers.** Still one response per question.

### Known, measured, carried forward

- **The probe is unthrottled.** Owner-only is all that limits how often a
  real embedding call can be fired. A rate limit belongs with Phase 10's
  quota work.
- **Chunk listing is capped at 200** and truncates rather than paginating.
- **A snippet can still mislead.** It is centred on the first query term the
  chunk contains — the fix for `REQ-010` sitting 550 characters into its
  chunk — but a chunk matching on a term the question does not contain still
  shows its head.
- **`ListQueueBroker` still has no acknowledgement.** Unchanged since
  Phase 3.

### Verified

664 backend tests, 95.44% coverage (gate 70%) · 172 frontend tests · ruff,
ruff-format, mypy, eslint clean · **10/10 import contracts kept** (no new
contract: the service depends on a protocol, which is what C3 already
covers) · no migration — this phase reads · gitleaks clean.

Both secret guards were verified by **deliberately breaking them**: a leaked
credential under its own name was caught by the name check, and one copied
out under an innocuous name passed that check and was caught only by the
value check. The probe's rank cross-check was verified the same way — a
one-off error in the reported ranks fails the test.

Driven in a headless browser as an owner: seventeen assertions, **zero
console errors and zero failed requests** (one request cancelled by
navigation, reported separately rather than counted as a failure).

## Phase 6a — requirement intelligence, grounded · delivered

The first phase that produces the artefact the product exists for: a set of
requirements extracted from a project's documents and signed off, one at a
time, by a person.

**Every stored requirement carries a verbatim span that was verified against
the real page text before the row was written.** A proposal whose quote is
not in any page does not become a requirement; it becomes an `unresolved`
entry carrying its reason. "Never invented" is therefore a property of the
write path rather than a line in a prompt.

- [ADR-0016](adr/0016-a-requirement-is-grounded-or-unresolved.md) — why
  every requirement carries a checked quote, why two engines merge, and why
  the mock emits schema-valid JSON.

### What was built

- **Three tables** (`requirement_runs`, `requirements`, `requirement_evidence`)
  and migration `0007_requirements`. `original_statement` is never
  overwritten by an edit, so what the document said survives every review.
- **Three new permissions** — `requirement:read`, `requirement:extract`
  (spends model calls, like `rag:query`), `requirement:review`. Owner gets
  them by construction from `frozenset(Permission)`.
- **Two engines.** A deterministic rule extractor with no model and no
  network, plus agents #2 (BRD extraction) and #3 (requirement analysis),
  merged, with `source_engine` recording `rule`, `model` or `both`.
- **The agent contract**, implemented for the first time: `app/agents/base.py`
  (versioned prompts, bounded calls, failures returned not raised) and
  `app/agents/structured.py` (native constrained decoding where it exists,
  prompted JSON where it does not, Pydantic validation on both paths).
- **A schema-aware mock**, so the whole agent path runs offline.
- **The review screen** — provenance panel, status filters, per-requirement
  approve / reject / edit, with an `unresolved` entry styled unlike a
  requirement and refused approval by both the API and the UI.
- **A deterministic eval** in `datasets/eval/requirements/` — rule
  precision, recall and grounding rate against a hand-checked golden set,
  zero model calls, running in the normal suite.

### Checks

881 backend tests (up from 671) at **95%** coverage · 204 frontend tests in
23 files · ruff, ruff-format, mypy, eslint clean · **11/11 import contracts
kept**, including new **C11** (the rule engine may not import `app.llm`) ·
`alembic check` reports no drift · gitleaks clean across backend, frontend,
docs, infra and datasets.

Four guards were verified by **deliberately breaking them**, each restored
after: C11 (adding one `app.llm` import), the grounding check (relaxed to
prefix matching), the ungrounded→`unresolved` rule, and the NFR
classification threshold. Each mutation failed the tests that claim it.

Run against the payments SRS **with no credentials** (rules only, 26
grounded requirements) and **with a live Gemini key** (27 grounded, 25 with
model-written acceptance criteria, 3 unresolved, 0 ungrounded). Both
produce a fully grounded set; they differ in coverage and classification,
which is the property the credential-free path was built to keep.

Driven in a headless browser: nine steps — sign in, find the nav entry,
pick a project, confirm `REQ-010` shows its page and exact sentence, confirm
an `unresolved` entry states why and offers no Approve, edit a requirement
and see what the document said beside it, approve, reject, filter — **zero
console errors**.

### Found by running it, with a green suite behind it

Three defects that no test would have caught, each now pinned by one that
fails without its fix:

1. The worker was never told to import `requirement_tasks`, so every run sat
   at `queued` for ever. A test now reads `docker-compose.yml` and fails if
   a module declaring a `@broker.task` is missing from the worker command.
2. A redelivered task re-extracted everything and died on a unique
   constraint. The task now refuses a run that is not `queued`.
3. Gemini rejects this phase's schema at `ainvoke` with HTTP 400, and the
   stale global `LLM_MAX_OUTPUT_TOKENS=1536` silently truncated every reply
   that got through. Both fixed; the ceiling is now opt-in and a truncated
   reply says so by name.

**Carried forward:** a second run replaces the list rather than merging
approvals into it; `ListQueueBroker` still has no acknowledgement; grounding
is lexical, so it proves a sentence exists, not that the extraction is a
fair reading of it.

## Phase 6b — gaps, risk and clarifications · delivered

Phase 6a answers *what do the documents say?* This answers the questions a
reviewer has next: what is missing, what contradicts what, what is too vague
to build, and what will hurt later. Plus the practical one — a re-extraction
no longer throws away every approval.

**Agent #4 (Requirement Resolution) moved to Phase 8**, where generated
architecture gives it real components to resolve against. Mapping
requirements to a component catalogue we invented would be advice nobody
asked for.

### The rule it turns on

6a's guard could not be reused: a gap is an absence, so there is nothing to
quote, and a guard that cannot be applied quietly stops existing. It was
restated per kind instead — a conflict must name two real requirements and
quote them, an ambiguity exactly one, a gap must be anchored by a
requirement or a category the project uses, a risk by at least one
requirement. Refused findings are counted on the run as `unanchored_count`,
the counterpart of `ungrounded_count`. [ADR-0017](adr/0017-a-finding-is-anchored-or-it-is-not-a-finding.md)
is the decision; `app/services/anchoring.py` is the enforcement.

Agents name requirements by run-local handle (`R1`, `R2`), never by
identifier, so a finding cannot reference another run or another tenant even
in principle. An unknown handle refuses the **whole** finding rather than
being dropped — keeping the handles that resolved would silently restate the
model's claim as one it never made.

### What was built

- Agents #5 (gap, ambiguity, conflict, clarification questions) and #6
  (risk), both `REASONING`, both with versioned prompts that say an empty
  finding list is a correct answer.
- `requirement_analysis_runs`, `requirement_findings`, `finding_requirements`
  and `clarification_questions` (migration `0008`), plus `carried_from_id`
  on `requirements`.
- A clarification lifecycle: answering records what a person said and
  nothing else; promoting is a separate act that creates a `proposed`
  requirement marked `source_engine = human` — the only requirement in the
  system with no document behind it, and it says so.
- Carry-forward on unchanged text, matched on the extractor's own words so
  a reworded requirement comes back `proposed`, and labelled "carried
  forward" so an inherited approval never reads as a fresh one.
- An analysis section on the existing requirements page, not a new route: a
  finding is meaningless away from the requirement it anchors to.

### Checks

ruff, ruff-format, mypy on 140 modules, **11 import contracts kept**, 990
backend tests at 95% coverage, 240 frontend tests, `alembic check` clean.

The anchoring guard was mutation-tested four ways — relax the requirement-id
check, relax the quote rule, drop an unknown handle instead of refusing the
finding, match carry-forward on `REQ-010` instead of the text — and each
time the test written for it failed, then passed again on restore. The
third is the one worth naming: under it a conflict between two *real*
requirements plus one invented survived every other check and was stored.

A seventeen-case deterministic eval
(`datasets/eval/requirements/findings/`) runs the real guard on every
commit, including a conflict naming a requirement that does not exist, an
ambiguity quoting wording the document does not contain, and a gap in a
subject the project never raises.

### Known gaps

The quote check is lexical, inherited from grounding — it proves a sentence
exists, not that a finding reads it fairly. A gap's `scope` anchor only
establishes adjacency to something the documents raised. Analysis reads an
extraction, so a requirement the extractor missed cannot be the subject of
a finding. `ListQueueBroker` still has no acknowledgement: the redelivery
guard makes a double delivery harmless but a lost one still strands a run
at `queued`.

## Phase 7 — multi-agent orchestration

LangGraph typed state with custom reducers, agent nodes, conditional routing,
parallel fan-out and join, `AsyncPostgresSaver` checkpointing, retry and
recovery, `interrupt()` approvals, workflow monitor over SSE.

**Watch:** resumability across a redeploy — test by rebuilding the graph
object against the same saver and resuming.

## Phase 8 — software design generation

Architecture, database and API design agents; Mermaid rendering; SQL and
OpenAPI emission; approval gates.

**Watch:** generated schemas must be structurally validated, not just returned.

## Phase 9 — code generation

Angular, FastAPI, model and test generation; Monaco viewer; code review agent;
**sandboxed** validation.

**Watch:** generated code never executes on the host. Isolated container, no
network, capped CPU/memory/time, non-root, destroyed after use.

## Phase 10 — multi-LLM and MCP

Provider registry, capability-aware routing, fallback with recorded reasons,
retry policy, circuit breaker, usage and cost metering, MCP client and server
with allow-lists and auth.

**Watch:** never silently change models without recording the provider and
model actually used, and the reason for the fallback.

## Phase 11 — production readiness

OpenTelemetry, Langfuse, Prometheus and Grafana; rate limiting; performance;
CD; AWS and Azure deployment documentation; backup and recovery.

## Documentation still to be written

Each lands with its phase, describing shipped code rather than intentions:
`FUNCTIONAL_REQUIREMENTS`, `NON_FUNCTIONAL_REQUIREMENTS`,
`FRONTEND_ARCHITECTURE`, `BACKEND_ARCHITECTURE`, `LANGGRAPH_WORKFLOW`,
`LLM_ARCHITECTURE`, `RAG_ARCHITECTURE`, `MCP_ARCHITECTURE`,
`API_DOCUMENTATION`, `DEPLOYMENT_GUIDE`, `TESTING_STRATEGY`.
