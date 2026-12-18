# ADR-0001: Enforce layering with import-linter

**Status:** Accepted · 2026-12-18

## Context

A platform with twelve agents, an orchestrator, a RAG pipeline and a provider
router has many plausible-looking imports that are architecturally wrong. The
most damaging is business logic importing `langgraph` or `langchain_core`:
once that happens, testing a pricing rule requires a model, a credential and a
network, and the test suite stops being run.

Layering documented in a README is a convention a reviewer has to remember at
11pm on a Friday.

## Decision

Declare the layers as `import-linter` contracts in `backend/pyproject.toml`
and run `lint-imports` in CI alongside ruff and mypy. Four contracts:

1. `api` → `orchestrator` → `services` → `repositories` → `database`
2. `agents` must not import `repositories` or `database`
3. `services` must not import `agents`, `llm`, `tools`, `orchestrator`,
   `langchain_core` or `langgraph`
4. `llm` must not import `agents`, `orchestrator` or `api`

## Consequences

**Good.** Business-logic tests need no credentials, no network and no
database; the Phase 1 unit suite runs in about a second. The boundary is
checked mechanically, so it does not erode. A violation is caught in seconds
with a precise message rather than in review, or never.

**Bad.** Occasionally the contract forces an indirection that feels like
ceremony — a service needing agent output must receive it as a parameter from
the orchestrator rather than reaching for it. That cost is real, and it is the
price of the benefit above.

**Also.** Adding a layer means updating the contracts. That is a feature: it
makes an architectural change a visible, reviewable diff.
