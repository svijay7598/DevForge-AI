"""enable pgvector extension

Phase 1 creates no tables — the schema is built incrementally, one migration
per phase, as the plan requires. What it must do is install the ``vector``
extension, because every later migration that adds an embedding column depends
on it and because /readyz asserts its presence.

Revision ID: 0001_enable_pgvector
Revises:
Create Date: 2026-12-18
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001_enable_pgvector"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")


def downgrade() -> None:
    # Deliberately not dropping the extension: other schemas in the same
    # database may depend on it, and dropping it would cascade to their
    # vector columns.
    pass
