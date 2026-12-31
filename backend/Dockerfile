# syntax=docker/dockerfile:1
# ---------------------------------------------------------------------------
# Builder — resolve dependencies from the committed lockfile.
# The dependency list is NOT duplicated here: uv reads pyproject.toml +
# uv.lock, so the image can never drift from the project definition.
# ---------------------------------------------------------------------------
FROM python:3.13-slim AS builder

# uv is installed from PyPI rather than copied from ghcr.io/astral-sh/uv:
# some corporate networks intercept ghcr.io and break anonymous token auth.
# PyPI is already a required dependency source, so this adds no new one.
RUN pip install --no-cache-dir uv==0.14.0

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Dependency layer: cached unless pyproject.toml or uv.lock changes.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev

# Project layer: rebuilt on any source change, deps stay cached above.
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# ---------------------------------------------------------------------------
# Runtime
# ---------------------------------------------------------------------------
FROM python:3.13-slim AS runtime

# No apt layer. The slim base already provides useradd, and the healthcheck
# below uses the Python stdlib instead of pulling in curl — one fewer package,
# one fewer network dependency at build time, smaller attack surface.
RUN useradd --create-home --uid 1000 devforge

WORKDIR /app

COPY --from=builder --chown=devforge:devforge /app /app

# The document volume mounts here. The directory has to exist in the image
# and be owned by the runtime user: Docker seeds a fresh named volume from
# whatever is at the mount point, and a volume created at a path the image
# does not have ends up root-owned and unwritable by a non-root process.
RUN mkdir -p /var/lib/devforge/documents \
    && chown -R devforge:devforge /var/lib/devforge

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER devforge
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD ["python", "-c", "import urllib.request as u,sys; sys.exit(0 if u.urlopen('http://127.0.0.1:8000/healthz', timeout=3).status==200 else 1)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
