# Database Design

PostgreSQL 17 with **pgvector** for embeddings and **pg_trgm** for keyword and
fuzzy search. One database holds both relational data and vectors, so a
document and its embeddings commit in the same transaction.

## Conventions

| Convention | Choice | Reason |
|---|---|---|
| Primary keys | `UUID` (`uuid4`) | Tenant data should not expose sequential ids or row counts |
| Timestamps | `created_at` / `updated_at`, `DateTime(timezone=True)`, UTC | `TimestampMixin` |
| Soft delete | `deleted_at` on tenant-owned tables | `SoftDeleteMixin`; audit tables are append-only |
| Enums | stored as `String`, not native PG enums | Adding a value must not require a migration lock |
| Money / cost | `NUMERIC(12,2)` / `NUMERIC(12,6)` | Never float |
| Constraint naming | explicit `NAMING_CONVENTION` on the metadata | Without it, autogenerate emits unstable names and the CI drift check reports phantom diffs |
| Isolation | `organization_id` on every tenant-owned table, filtered in the repository layer | A filter that lives only in the API layer is not an isolation guarantee |

## Migration policy

One migration per phase, built incrementally. Migration `0001` installs the
`vector` extension and creates no tables — Phase 1 has no domain model yet.
Migration `0002` creates the eight identity, tenancy and project tables
(nine rows in `pg_tables`, counting Alembic's own `alembic_version`).

The metadata carries an explicit `NAMING_CONVENTION`. Without it, autogenerate
produces unnamed constraints and the drift check becomes noise on every run.

CI runs a **drift check**: it autogenerates a revision and fails if the result
is non-empty, which catches a model edit that was never migrated.

LangGraph checkpoint tables are created by `AsyncPostgresSaver.setup()` at
boot and are intentionally outside Alembic's control.

## Schema by phase

### Phase 2 — identity, tenancy, projects · **shipped** (migration `0002`)

`organizations` · `users` · `organization_members` · `refresh_tokens` ·
`projects` · `project_members` · `project_settings` · `audit_logs`

Two changes from the Phase 0 sketch, both deliberate:

- **No `roles` / `permissions` / `user_roles` tables.** The capability matrix
  is a dict in `app/models/enums.py`. These are code capabilities, and a role
  gaining a permission should be a reviewable diff rather than an `UPDATE`
  statement. A membership row carries a role string; the role's meaning lives
  in version control.
- **`refresh_tokens` and `audit_logs` added.** `refresh_tokens` holds
  `token_hash` (unique), `family_id`, `used_at` and `revoked_at` — the
  rotation and family-revocation scheme of ADR-0007. `audit_logs` has a
  nullable `actor_user_id` with `ON DELETE SET NULL`, so removing a user
  cannot erase the record of what they did.

`projects` has a unique constraint on `(organization_id, slug)` — scoped, not
global, so two tenants may both own a project called `payments-platform`. It
soft-deletes via `deleted_at`, which the tenant-scoped repository filters out
by default.

### Phase 3 — documents · **shipped** (migration `0003`)
`documents` · `document_pages` · `document_processing_jobs`

Note the difference from the Phase 0 sketch: there is **no
`document_versions`**. Versioning was deferred — see IMPLEMENTATION_PLAN.md
— and `document_pages` took its place, because Phase 4 embeds and cites
*pages*, and a 400-page PDF's text has no business being loaded every time
someone lists documents.

`documents` carries `filename` (sanitised, display only), `content_type` (what
we **detected**, not what the client declared), `file_format`, `kind`,
`size_bytes`, `checksum`, `storage_key`, `status`, `page_count`,
`character_count`, `pagination_fidelity`, `has_text_layer`, `error_message`
and `doc_metadata`.

- `UNIQUE (project_id, checksum)` makes re-uploading identical bytes a 409
  rather than a second row. The repository's duplicate lookup deliberately
  includes soft-deleted rows, because the constraint does not know about
  `deleted_at` and the alternative is an `IntegrityError` instead of a clean
  message.
- `pagination_fidelity` is the honest-numbering column: `exact` for PDF,
  `approximate` for DOCX, `none` for text. See
  [ADR-0009](adr/0009-page-fidelity-and-document-extraction.md).
- `has_text_layer = false` marks a scan — parsed correctly, contains no
  selectable text. Distinct from `status = 'failed'`.

`document_pages` is `(document_id, page_number)` unique, 1-based, and carries
`organization_id` directly: Phase 4 will query pages to build a retrieval
corpus, and a tenant filter that depends on remembering to join through
`documents` is a filter that will eventually be forgotten.

`document_processing_jobs` keeps every attempt, successful or not, so “why is
this document stuck?” is a query rather than a log search.

### Phase 4 — retrieval, conversations and usage · **shipped** (migration `0004`)
`document_chunks` · `rag_conversations` · `rag_messages` · `rag_citations` ·
`llm_usage`

`document_chunks.embedding` is `VECTOR(768)`, matching
`sentence-transformers/all-mpnet-base-v2`. The width is written down once, in
`app/models/rag.py::EMBEDDING_DIMENSIONS` — SQLAlchemy builds the column at
import time, so it cannot come from settings — and
`assert_embedding_dimension` reconciles it with `EMBEDDING_DIM` in the
application lifespan. That check is **fatal in every environment**, unlike
the other configuration guards, because a width mismatch has no safe
degraded mode: two vector spaces sharing one index make every distance
arithmetically valid and semantically meaningless.

The **HNSW** index is hand-written in the migration —
`USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)` —
because Alembic cannot infer build parameters. It is *also* declared in the
model's `__table_args__`, which is not duplication for its own sake: the CI
drift check compares the live schema against the model metadata, and an
index the model does not know about would be proposed for deletion on every
autogenerate run.

Project scoping is a `WHERE` clause applied *before* similarity, in the same
statement as the `ORDER BY ... <=>`. This is a correctness requirement, not
an optimisation: a post-filter on the global top-k reads another tenant's
text into the process and silently returns fewer rows than asked for.
`hnsw.ef_search` and `hnsw.iterative_scan` are set per transaction with
`SET LOCAL`, so the values cannot leak onto the next checkout of a pooled
connection.

`embedding_model` is stored on every chunk and is a query predicate.
Searching a corpus built by one model with a query embedded by another is
refused outright.

**Citations are denormalised on purpose.** `rag_citations` copies the
document filename, page range and pagination fidelity rather than joining to
`documents`. An answer given in March must still say what it cited after the
document is deleted in April, and a foreign-key join would turn that history
into nulls. The foreign keys are `ON DELETE SET NULL` for the same reason.

`llm_usage` records **every** model call, successful or not: a request
rejected with a 429 after 800 prompt tokens has consumed quota, and a table
that only records successes understates spend by exactly the amount nobody is
watching. `cost_usd` is `NUMERIC(12,6)` and **nullable** — written as NULL
until Phase 10 resolves prices from the model registry, because a zero would
read as "this call was free".

Indexing state lives on `documents` (`indexing_status`, `chunk_count`,
`embedding_model`, `indexed_at`, `indexing_error`) rather than in a side
table. It is one-to-one with the document and read on every list request, and
it is tracked separately from `status` because the two genuinely differ: a
document can extract perfectly and still fail to embed.

### Phase 6 — requirements
`requirements` · `requirement_dependencies` · `requirement_traceability` ·
`requirement_approvals` · `requirement_gaps` · `requirement_risks`

`requirements` keeps `source_document_id`, `source_page` and
`confidence_score` so every requirement is traceable to its origin.

### Phase 7 — agents and workflows
`agent_definitions` · `agent_configurations` · `agent_executions` ·
`workflow_definitions` · `workflow_executions` · `workflow_events` ·
`human_approvals`

### Phase 8–9 — generated artefacts
`architecture_documents` · `database_schemas` · `api_specifications` ·
`generated_artifacts` · `code_review_reports` · `validation_reports`

### Phase 10 — LLM management
`llm_providers` · `llm_models` · `llm_routing_rules` · `llm_usage` ·
`llm_provider_health`

`llm_providers.encrypted_api_key` holds ciphertext only. `llm_models` is
populated by `scripts/sync_models.py` from each provider's own models
endpoint — **no model id or price is ever written into Python**. Models that
disappear are marked `available = false` rather than deleted, because historic
`llm_usage` rows must keep resolving.

`llm_usage` records the **actually used** provider and model, prompt and
completion tokens, latency, `fallback_reason`, the `pricing_version` used for
the cost calculation, and attribution to an agent execution, workflow run and
project.

### Phase 11 — audit
`audit_logs` · `access_logs` · `tool_execution_logs` — append-only.

## Connection management

`pool_pre_ping=True` (survives Postgres restarts), `pool_size=10`,
`max_overflow=20`, `expire_on_commit=False`. `session_scope()` is the
transactional boundary: commit on success, rollback on any exception.
