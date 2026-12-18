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

### Phase 4 — chunks and embeddings
`document_chunks` · `knowledge_sources` · `retrieval_history`

`document_chunks.embedding` is `VECTOR(768)` — matching
`sentence-transformers/all-mpnet-base-v2`. `EMBEDDING_DIM` is a single
constant, and a startup assertion fails loudly if the configured model's
dimension differs from the column, so embeddings from incompatible models can
never be mixed in one index.

An **HNSW** index is created on the embedding column once there is data
(`vector_cosine_ops`). Project scoping is a `WHERE` clause applied *before*
similarity — a correctness requirement, not an optimisation.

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
