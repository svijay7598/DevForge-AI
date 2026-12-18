# Implementation Plan

Living roadmap. Each phase is a review checkpoint: it ends with something that
runs, is tested, and is honestly described.

## Status

| Phase | Scope | State |
|---|---|---|
| 0 | Architecture and documentation | **Done** |
| 1 | Foundation | **Done** |
| 2 | Authentication and project management | Not started |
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

## Phase 2 — authentication and project management

JWT access/refresh, RBAC, organisation and project tenancy, project CRUD and
settings, Angular guards and project screens.

**Watch:** tenant isolation belongs in the repository layer. A route guard is
a UX affordance, not a security control.

## Phase 3 — document management

Upload with extension *and* magic-byte validation, size limits, PyMuPDF and
python-docx extraction, versioning, background processing jobs, SSE status.

**Watch:** page-number fidelity. Every citation downstream depends on it.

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
