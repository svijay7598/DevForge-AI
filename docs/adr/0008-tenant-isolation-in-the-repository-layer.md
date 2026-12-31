# ADR-0008 — Tenant isolation lives in the repository layer

**Status:** Accepted · Phase 2

## Context

DevForge AI is multi-tenant: an organisation owns projects, and later
documents, requirements, embeddings and generated code. Every one of those
queries must be scoped to the caller's organisation. There are three common
places to enforce that, and only one of them fails safe.

1. **In the route or a guard.** Every new endpoint is a new chance to forget.
   The failure mode is silent and total.
2. **In the service layer.** Better, but services grow helper methods, and a
   helper that queries without the filter is indistinguishable at a glance
   from one that does.
3. **In the repository.** The filter is applied where the query is built, so
   a query that forgets it is not possible to write through the normal API.

A fourth option, Postgres row-level security, was considered and deferred:
it would require the request's tenant to be set as a session variable on
every pooled connection, which interacts badly with connection reuse and with
Alembic. It remains the right long-term defence in depth.

## Decision

`TenantScopedRepository` is constructed **with** an `organization_id` and
exposes `scoped()`, which returns a `Select` already filtered by it — and by
`deleted_at IS NULL` where the model is soft-deletable. Every read in a
tenant-scoped repository starts from `scoped()`.

`Repository.get()` is **overridden** in the tenant-scoped subclass.
`AsyncSession.get()` loads by primary key and would bypass the filter
entirely; leaving it inherited would have left a correct-looking method that
quietly crosses tenants.

Services receive an `AuthContext` and construct repositories from
`context.organization_id`. A service cannot ask for another tenant's data
because it has no way to name one.

## Consequences

**Good.** The dangerous operation is the one you have to go out of your way
to perform. A reviewer checking a new endpoint asks one question — does it
use a tenant-scoped repository — rather than auditing every query.

**Good.** The resulting behaviour is also the right one for information
disclosure: a cross-tenant id produces a 404 identical to a nonexistent one,
because the row simply is not in the result set. There is no branch that
could be written to distinguish them.

**Cost.** Repositories for globally scoped entities — users, organisations,
refresh tokens — must deliberately extend the plain `Repository`, and access
control for those is a service-layer concern. That split is a thing to know;
it is documented at the top of `identity_repository.py`.

**Not covered.** This protects queries made through repositories. Raw SQL and
future vector search must opt in explicitly. Phase 4's pgvector retrieval is
the next place this has to hold, and the project filter there must be a
`WHERE` clause applied *before* similarity, not a post-filter on results.
