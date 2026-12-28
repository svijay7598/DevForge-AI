"""citation support verdicts

Since Phase 4 a citation has meant "this passage was retrieved and the model
referenced it". It has never meant "this passage says what the sentence
citing it says", and the UI renders the two identically. These columns hold
the difference.

Both are nullable, and NULL is deliberately *not* the same as ``unchecked``.
Every citation written before this migration has no verdict because nothing
ever looked at it, which is a different statement from "we looked and could
not tell" -- and the two are rendered differently. Backfilling them to
``unchecked`` would destroy that distinction to save a nullable column.

Revision ID: 0006_citation_support
Revises: 0005_hybrid_search
Create Date: 2026-12-28 12:08:09.170004
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_citation_support"
down_revision: str | None = "0005_hybrid_search"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("rag_citations", sa.Column("support", sa.String(length=20), nullable=True))
    op.add_column("rag_citations", sa.Column("support_detail", sa.Text(), nullable=True))
    # NULL here means routing never ran, which is not the same as having
    # classified the question and found nothing special about it.
    op.add_column("rag_messages", sa.Column("query_class", sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column("rag_messages", "query_class")
    # Lossy, and only in one direction: the verdicts go, the citations stay.
    # Nothing downstream reconstructs them, so a downgrade simply returns to
    # Phase 5a's position of not knowing.
    op.drop_column("rag_citations", "support_detail")
    op.drop_column("rag_citations", "support")
