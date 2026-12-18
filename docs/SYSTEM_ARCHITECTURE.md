# System Architecture

## 1. Shape of the system

```
                         DEVFORGE AI
                              |
            +-----------------+-----------------+
            |                                   |
      ANGULAR 22                            FASTAPI
      frontend/                             backend/
            |                                   |
            |                          middleware (correlation id, CORS)
            |                                   |
            |                          api/v1  (thin HTTP layer)
            |                                   |
            |                          orchestrator  (LangGraph)
            |                                   |
            |              +--------------------+--------------------+
            |              |                    |                    |
            |          services              agents                 llm
            |         (business logic)    (12 specialists)   (registry, router,
            |              |                    |             fallback, usage)
            |          repositories          tools / mcp              |
            |              |                    |                    |
            |              +--------------------+--------------------+
            |                                   |
            |                              rag / vectorstore
            |                                   |
            +-----------------------------------+
                                                |
                     +--------------+-----------+-----------+
                     |              |                       |
                PostgreSQL      pgvector                  Redis
                                                     (cache, queue,
                                                      breaker state)
```

Three deployable processes plus two data services: **api** (FastAPI), **worker**
(taskiq), **web** (nginx serving the Angular bundle), **postgres**
(with pgvector) and **redis**.

## 2. Layering, and why it is enforced

Layers are declared as `import-linter` contracts in
`backend/pyproject.toml` and verified on every CI run. They are not a
convention a reviewer has to remember.

| # | Contract | What it buys |
|---|---|---|
| C1 | `api` → `orchestrator` → `services` → `repositories` → `database` | No upward imports; the dependency direction stays acyclic |
| C2 | `agents` must not import `repositories` or `database` | Agents reach data through tools/services, so persistence cannot be driven by a model's output path |
| C3 | `services` must not import `agents`, `llm`, `tools`, `orchestrator`, `langchain_core` or `langgraph` | **The most valuable rule.** Business logic stays runnable with no credentials, no network and no model. Its tests are fast and deterministic |
| C4 | `llm` must not import `agents`, `orchestrator` or `api` | The model router stays independent of who calls it, so it can be tested and replaced in isolation |

C3 is what makes the Phase 1 test suite possible: 49 backend unit tests run in
about a second with nothing but Python.

## 3. Request flow

1. **Middleware** mints or accepts an `X-Correlation-ID` and binds it to a
   context variable. Every log line and every error body carries it.
2. **API layer** validates input with Pydantic and delegates immediately.
   Routes contain no business logic.
3. **Service layer** holds the rules. It owns the unit of work and the
   transaction boundary.
4. **Repository layer** is the only code that builds queries.
5. **Errors** become RFC 7807 `application/problem+json` through a single set
   of handlers, so the frontend has exactly one error shape to understand.

## 4. The AI stack (Phases 4–10)

Deliberately separate from the business stack:

- **`orchestrator/`** — LangGraph `StateGraph` with a typed `TypedDict` state,
  custom reducers, deterministic routing, a hard iteration cap, Postgres
  checkpointing and `interrupt()` for human approval.
- **`agents/`** — one module per specialist. Every agent declares an input and
  output Pydantic schema, loads its prompt from a versioned `.md` file, runs a
  bounded tool loop and **returns** failures rather than raising, so one agent
  failing escalates to a human instead of aborting the workflow.
- **`llm/`** — provider registry, capability-aware router, fallback with a
  recorded reason, retry policy, circuit breaker and usage/cost metering.
- **`rag/`** — ingestion, extraction (page numbers preserved), chunking,
  embeddings, retrieval, reranking and citation validation.
- **`tools/` and `mcp/`** — the only paths by which an agent touches the
  outside world, both behind explicit allow-lists.

## 5. Real-time updates

Server-Sent Events, not WebSockets: the traffic is one-directional
(server → browser) and SSE survives proxies and reconnects with far less
machinery. Two client shapes are needed, because `EventSource` cannot issue a
POST or set headers:

- **GET streams** — native `EventSource`.
- **POST streams** — `fetch` + `response.body.getReader()` with manual SSE
  frame parsing.

Operationally this requires `proxy_buffering off`, `proxy_cache off` and a long
`proxy_read_timeout` in nginx (already configured in `frontend/nginx.conf`) —
without them nginx buffers the stream and the UI silently freezes.

## 6. Data

One PostgreSQL instance holds relational data **and** vectors (pgvector), which
removes a whole class of consistency problems that a separate vector database
introduces: a document and its embeddings commit in the same transaction.
Redis handles caching, the task queue, circuit-breaker state shared between
processes, and the buffered LLM usage writes.

LangGraph's checkpoint tables are created by the checkpointer's own `setup()`
at boot and are deliberately **not** Alembic-managed — they belong to the
library, not to our schema.

## 7. Configuration

A single `pydantic-settings` object in `backend/app/core/config.py`, loaded
from the repo-root `.env`, cached with `lru_cache`, secrets held as
`SecretStr`. The project rule is that **no other module reads `os.environ`**.
That is what makes configuration testable: a test constructs
`Settings(_env_file=None, ...)` and is fully isolated from the developer's
machine.

## 8. Decisions

Significant choices are recorded in [adr/](adr/). Start with
[ADR-0001](adr/0001-enforce-layering-with-import-linter.md).
