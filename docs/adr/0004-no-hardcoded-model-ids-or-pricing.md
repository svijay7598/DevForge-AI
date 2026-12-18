# ADR-0004: No hardcoded model ids or pricing

**Status:** Accepted · 2026-12-18

## Context

While planning this platform we tried to pin down the current free-tier model
lists for Groq and Gemini. Official pages, vendor documentation and
third-party aggregators **contradicted each other** — different model counts,
different names, different rate limits, some pages clearly stale. Gemini's own
pricing page and rate-limit pages referenced different version numbers.

That is not a research failure; it is the actual state of the world. Model
catalogues and prices change faster than any constant in a source file.

A hardcoded model id produces a confident runtime 404. A hardcoded price
produces something worse: a cost report that is quietly wrong, which nobody
notices until finance asks.

## Decision

No model id and no price is ever written into Python.

- `scripts/sync_models.py` queries each configured provider's own models
  endpoint and upserts the results into `llm_models`.
- Pricing comes from three merged layers, highest precedence last:
  `litellm.model_cost` → `backend/config/models.yaml` (capability flags and
  overrides) → admin-edited database rows.
- Models that disappear from a provider are marked `available = false`, never
  deleted, because historic `llm_usage` rows must keep resolving.
- Every `llm_usage` row stores the `pricing_version` used, so a later price
  change never retroactively rewrites history.
- Routing targets a **task role**, never a model name.

## Consequences

**Good.** A provider adding or retiring a model requires a sync, not a
release. Costs stay auditable. Switching providers is configuration.

**Bad.** More moving parts than a dictionary of constants: a sync script, a
merge order, a seeding path, and a failure mode where the registry is empty on
a fresh database. The mock provider covers that last case — the platform boots
and runs with an empty registry and no credentials.
