"""hybrid search: lexical indexes and retrieval provenance

Phase 5a gives retrieval two more arms beside the vector search, and records
what the arms did so an answer can be explained afterwards.

``document_chunks.text_search`` is a *generated* column rather than something
the ingestion path writes. Two reasons: the corpus that already exists becomes
keyword-searchable the moment this runs, with no backfill and no re-embedding;
and a generated column cannot drift out of step with ``text``, which a trigger
or an application-side write both could.

Revision ID: 0005_hybrid_search
Revises: 0004_rag
Create Date: 2026-12-24 11:12:50.024455
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_hybrid_search"
down_revision: str | None = "0004_rag"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # infra/docker/init-pgvector.sql already does this, but that script only
    # runs when the data volume is created. A database provisioned any other
    # way -- a managed instance, a restored dump -- would reach the trigram
    # index below without the extension and fail there instead of here.
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.add_column(
        "document_chunks",
        sa.Column(
            "text_search",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('english', text)", persisted=True),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_chunk_text_search",
        "document_chunks",
        ["text_search"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_chunk_text_trgm",
        "document_chunks",
        ["text"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"text": "gin_trgm_ops"},
    )

    op.add_column(
        "rag_citations", sa.Column("retrieval_sources", sa.String(length=60), nullable=True)
    )
    # A chunk found only by a lexical arm has no cosine distance. Keeping the
    # column NOT NULL would force a 0.0, which renders as a perfect match.
    op.alter_column(
        "rag_citations",
        "distance",
        existing_type=sa.DOUBLE_PRECISION(precision=53),
        nullable=True,
    )

    op.add_column("rag_messages", sa.Column("retrieval_query", sa.Text(), nullable=True))
    # server_default, not just nullable=False: this table has rows already and
    # Postgres has to put something in them. The default is dropped straight
    # afterwards so the application stays the only thing deciding the value --
    # a lingering server default is how a column quietly stops being written.
    op.add_column(
        "rag_messages",
        sa.Column("retrieval_attempts", sa.Integer(), nullable=False, server_default="1"),
    )
    op.alter_column("rag_messages", "retrieval_attempts", server_default=None)
    op.add_column(
        "rag_messages", sa.Column("retrieval_strategy", sa.String(length=40), nullable=True)
    )
    op.add_column("rag_messages", sa.Column("retrieval_grade_reason", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("rag_messages", "retrieval_grade_reason")
    op.drop_column("rag_messages", "retrieval_strategy")
    op.drop_column("rag_messages", "retrieval_attempts")
    op.drop_column("rag_messages", "retrieval_query")

    # Lossy, and deliberately so. Any citation produced by a lexical-only
    # match has a NULL distance, and restoring NOT NULL has to put something
    # there. 0.0 is wrong -- it means "identical" -- but the alternative is a
    # downgrade that fails outright on any database that has served a Phase 5
    # answer. Recorded here so nobody later reads those zeroes as measurements.
    op.execute("UPDATE rag_citations SET distance = 0 WHERE distance IS NULL")
    op.alter_column(
        "rag_citations",
        "distance",
        existing_type=sa.DOUBLE_PRECISION(precision=53),
        nullable=False,
    )
    op.drop_column("rag_citations", "retrieval_sources")

    op.drop_index(
        "ix_chunk_text_trgm",
        table_name="document_chunks",
        postgresql_using="gin",
        postgresql_ops={"text": "gin_trgm_ops"},
    )
    op.drop_index("ix_chunk_text_search", table_name="document_chunks", postgresql_using="gin")
    op.drop_column("document_chunks", "text_search")
    # pg_trgm is left installed. Dropping it would break anything else in the
    # database that uses it, and an unused extension costs nothing.
