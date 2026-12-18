# DevForge AI

**From Business Requirements to Intelligent Software.**

DevForge AI ingests business and technical documentation — BRD, SRS, FRD,
API and database specs — and drives it through specialised AI agents to
produce structured requirements, architecture, schemas, API specifications,
code, reviews and validation reports. A human approves at every meaningful
checkpoint.

> **Status: Phase 1 (Foundation) complete.** The platform runs, is tested and
> is observable end to end. No AI agents exist yet — see
> [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) for what each
> phase delivers and in what order.

---

## Requirements

| Tool | Version | Why |
|---|---|---|
| Docker Desktop | 29+ with Compose v2/v5 | runs the whole stack |
| Node.js | **≥ 24.15.0** (or 22.22.3+, or 26+) | Angular 22 refuses to start below this |
| `uv` | 0.14+ | Python dependency management |
| Python | 3.13 (container) / 3.13+ locally | backend runtime |

Check everything at once:

```bash
make check-tools        # or: .\make.ps1 check-tools
```

## Quick start

```bash
cp .env.example .env    # then fill in what you need; all LLM keys may stay blank
make setup              # install backend + frontend dependencies
make dev                # build and start the stack
make migrate            # apply database migrations
```

| Service | URL |
|---|---|
| API docs | http://localhost:8000/docs |
| Web app | http://localhost:4200 |
| Liveness | http://localhost:8000/healthz |
| Readiness | http://localhost:8000/readyz |
| Postgres | `localhost:5433` (5433, not 5432, to avoid clashing with a local install) |

Running with **no LLM credentials at all is a supported mode** — the platform
falls back to a deterministic mock provider. That is also how CI runs.

## Common tasks

```bash
make help               # list every task
make test               # backend unit + frontend unit tests
make test-integration   # integration tests (stack must be running)
make lint               # ruff, import contracts, mypy, tsc, eslint
make logs               # tail all service logs
make clean              # stop the stack AND DELETE its volumes
```

Windows users without `make` can use `.\make.ps1 <task>` or `make.cmd <task>` —
same task names.

## Layout

```
backend/     FastAPI + LangGraph + RAG + agents  (Python 3.13)
frontend/    Angular 22 — standalone, signals, zoneless
infra/       container support files
docs/        architecture documentation and ADRs
datasets/    evaluation golden sets
```

## Architecture in one paragraph

A thin FastAPI layer delegates to services, which delegate to repositories.
AI concerns live in a separate stack — agents, orchestrator, llm, rag, tools —
and the two are kept apart by **import-linter contracts enforced in CI**, not
by convention. That separation is what lets the business-logic test suite run
with no credentials, no network and no database. See
[docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md).

## Security

- `.env` is git-ignored and was committed to `.gitignore` before any other file.
- Provider API keys are never returned by the API after being saved, and never
  reach the browser.
- Generated code is **never executed on the host** — see
  [docs/SECURITY_DESIGN.md](docs/SECURITY_DESIGN.md).
- Retrieved document content is treated as untrusted data, never as instructions.
