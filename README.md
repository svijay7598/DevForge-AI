# DevForge AI

**From Business Requirements to Intelligent Software.**

DevForge AI ingests business and technical documentation — BRD, SRS, FRD,
API and database specs — and drives it through specialised AI agents to
produce structured requirements, architecture, schemas, API specifications,
code, reviews and validation reports. A human approves at every meaningful
checkpoint.

> **Status: Phase 4 (Traditional RAG) complete — the first end-to-end
> milestone.** You can create an account, manage projects inside your own
> organisation with tenant isolation enforced in the repository layer, upload
> BRD/SRS/FRD documents as PDF, Word, Markdown or plain text, and then **ask
> questions about them and get answers cited back to the document and page**.
> Uploads are validated by content as well as by name, extracted in a
> background worker, chunked and embedded, and their status streams back live.
> Page numbers carry a stated fidelity — `exact`, `approximate` or `none` —
> and citations render that fidelity rather than hiding it.
>
> **Out of the box it runs with no API keys at all.** The default embedder is
> local and the default chat provider is a deterministic mock, so the whole
> stack boots, answers and records usage with zero credentials — which is also
> how CI runs it. Gemini is opt-in per project. See
> [ADR-0010](docs/adr/0010-offline-embedding-backend.md) for why the offline
> embedding backend exists and what it cannot do.
>
> **Three embedding backends**, chosen with `EMBEDDING_BACKEND`:
> `deterministic` (offline, lexical, the zero-credential default),
> `sentence-transformers` (the local `all-mpnet-base-v2`), and `azure-openai`
> (`text-embedding-3-small` at 768 dimensions). The last one is the only one
> that sends document text off the machine —
> [ADR-0012](docs/adr/0012-azure-openai-embeddings.md).
>
> No multi-agent orchestration yet — see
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
cp .env.example .env    # all LLM keys may stay blank

# JWT_SECRET has no default, by design — generate one:
python -c "import secrets; print(secrets.token_urlsafe(64))"
#   ...and paste it into JWT_SECRET= in .env

make setup              # install backend + frontend dependencies
make dev                # build and start the stack
make migrate            # apply database migrations
```

Without `JWT_SECRET` the API starts but every sign-in returns 500, and the
startup log says so by name. In production the same check refuses to start at
all rather than running unauthenticatable. Open http://localhost:4200 and
create the first account — registration also creates your organisation and
makes you its owner.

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
- Passwords are hashed with `argon2id`. Access tokens live 30 minutes and are
  held in browser memory only; refresh tokens rotate on every use, are stored
  as SHA-256 hashes, and replaying one revokes the whole token family.
- Tenant isolation is enforced in the repository layer, not in route guards.
- Provider API keys are never returned by the API after being saved, and never
  reach the browser.
- Generated code is **never executed on the host** — see
  [docs/SECURITY_DESIGN.md](docs/SECURITY_DESIGN.md).
- Retrieved document content is treated as untrusted data, never as instructions.
