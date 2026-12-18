# ADR-0003: taskiq as the background worker

**Status:** Accepted · 2026-12-18 · supersedes the initial plan's choice of arq

## Context

Document extraction, embedding generation and workflow execution are
long-running and must not block a request. The backend is async end to end, so
Celery's synchronous worker model would force a second execution style and a
second database session pattern throughout the codebase.

`arq` was the planned choice. On first dependency resolution it turned out
that `arq` 0.28 requires `redis[hiredis]>=4.2,<6`, which is incompatible with
redis-py 8.x. The options were to pin redis-py back to 5.x — a version nearing
end of life — or to choose a different worker.

## Decision

Use **taskiq** with **taskiq-redis**, which requires `redis>=8.0,<9` and is
async-native.

## Consequences

**Good.** redis-py stays current. taskiq is async-native, has typed tasks,
middleware, a result backend and a scheduler — all of which Phases 3, 4 and 10
need. No second execution model.

**Bad.** taskiq is less widely deployed than Celery, so there is less material
to search when something goes wrong. Its scheduler is less battle-tested than
Celery Beat.

**Revisit if.** We need a Celery-specific capability, or taskiq's maintenance
slows. The broker is isolated in `app/workers/broker.py`, so the blast radius
of a change is small.
