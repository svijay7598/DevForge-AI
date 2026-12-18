# ADR-0002: uv with a committed lockfile

**Status:** Accepted · 2026-12-18

## Context

The predecessor project pinned Python dependencies with `>=` floors and no
lockfile, so two developers could resolve different versions from the same
commit. Worse, its Dockerfile **duplicated the dependency list by hand** to
get layer caching, which meant `pyproject.toml` and the image could silently
disagree.

## Decision

Use `uv` with a committed `uv.lock`. The Dockerfile copies only
`pyproject.toml` and `uv.lock` into the dependency layer and runs
`uv sync --frozen`. CI also installs with `--frozen`.

## Consequences

**Good.** Reproducible builds. Layer caching without duplication — the image
cannot drift from the project definition. `--frozen` fails the build if
someone edits dependencies without re-locking, which converts a silent class
of bug into a loud one.

**Bad.** `uv` is a newer tool and one more thing to install; `make check-tools`
and the README cover it.

**Note.** `uv` is installed in the Docker builder from **PyPI**, not copied
from `ghcr.io/astral-sh/uv`. Some corporate networks intercept ghcr.io and
break anonymous token auth — which happened on this project's first build.
PyPI is already a required source, so this adds no new dependency.
