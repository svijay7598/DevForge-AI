# Implementation Plan

Living roadmap. Each phase is a review checkpoint: it ends with something that
runs, is tested, and is honestly described.

## Status

| Phase | Scope | State |
|---|---|---|
| 0 | Architecture and documentation | **Done** |
| 1 | Foundation | **Done** |
| 2 | Authentication and project management | **Done** |
| 3 | Document management | Not started |
| 4 | Traditional RAG — *first end-to-end milestone* | Not started |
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

## Phase 4 — traditional RAG · first milestone

Chunking with configurable size and overlap, local `all-mpnet-base-v2`
embeddings (768-d), pgvector with an HNSW index, metadata-filtered similarity
search, RAG API, Angular chat with citations showing document and page.

Also ships the **minimal `llm/` facade** — `get_chat_model(role)`, the mock
provider, and `llm_usage` writes — so Phases 4–9 are not written against an
interface that Phase 10 replaces.

**Watch:** the project filter must be a `WHERE` clause applied *before*
similarity, not a post-filter on top-k.

**Milestone:** upload an SRS PDF → ask a question → receive an answer with
correct citations including the source page.

## Phase 5 — agentic RAG

Query understanding and classification, retrieval routing, hybrid search
(vector + BM25/trigram), retrieval-quality grading, query reformulation,
reranking, citation validation, insufficient-evidence detection.

**Watch:** retrieved content is untrusted data and must never be able to
override system instructions or tool permissions.

## Phase 6 — requirement intelligence

BRD extraction, requirement analysis, resolution, gap and risk agents;
requirement approval workflow; traceability.

**Watch:** unknowns must be marked `unresolved`, never invented.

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
