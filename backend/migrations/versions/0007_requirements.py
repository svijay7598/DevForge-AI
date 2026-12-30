"""requirements, their provenance, and the runs that produced them

Three tables. ``requirement_evidence`` is the one that carries the design:
it holds the document, page and verbatim span a requirement was taken from,
and the service refuses to write a requirement without at least one such
row. "Grounded or unresolved" is therefore enforceable by reading the
database, not only by trusting the extractor.

No backfill, because there is nothing to backfill from -- requirements did
not exist before this revision. The downgrade is genuinely destructive and
says so.

Revision ID: 0007_requirements
Revises: 0006_citation_support
Create Date: 2026-12-30 12:12:48.452890
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_requirements"
down_revision: str | None = "0006_citation_support"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "requirement_runs",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("used_rules", sa.Boolean(), nullable=False),
        sa.Column("used_model", sa.Boolean(), nullable=False),
        sa.Column("model_id", sa.String(length=120), nullable=True),
        sa.Column("prompt_versions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("brd_profile", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("document_count", sa.Integer(), nullable=False),
        sa.Column("requirement_count", sa.Integer(), nullable=False),
        sa.Column("unresolved_count", sa.Integer(), nullable=False),
        sa.Column("ungrounded_count", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("requested_by_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_requirement_runs_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_requirement_runs_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_id"],
            ["users.id"],
            name=op.f("fk_requirement_runs_requested_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_requirement_runs")),
    )
    op.create_index(
        "ix_requirement_run_project", "requirement_runs", ["project_id", "created_at"], unique=False
    )
    op.create_index(
        op.f("ix_requirement_runs_organization_id"),
        "requirement_runs",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_requirement_runs_project_id"), "requirement_runs", ["project_id"], unique=False
    )
    op.create_table(
        "requirements",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("external_ref", sa.String(length=60), nullable=True),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("original_statement", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("category", sa.String(length=60), nullable=True),
        sa.Column("priority", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("source_engine", sa.String(length=20), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("acceptance_criteria", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("dependencies", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("unresolved_reason", sa.Text(), nullable=True),
        sa.Column("reviewed_by_id", sa.UUID(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_requirements_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_requirements_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_id"],
            ["users.id"],
            name=op.f("fk_requirements_reviewed_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["requirement_runs.id"],
            name=op.f("fk_requirements_run_id_requirement_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_requirements")),
        sa.UniqueConstraint("run_id", "ordinal", name="uq_requirement_run_ordinal"),
    )
    op.create_index(
        "ix_requirement_project_ref", "requirements", ["project_id", "external_ref"], unique=False
    )
    op.create_index(
        "ix_requirement_project_status", "requirements", ["project_id", "status"], unique=False
    )
    op.create_index(
        op.f("ix_requirements_organization_id"), "requirements", ["organization_id"], unique=False
    )
    op.create_index(
        op.f("ix_requirements_project_id"), "requirements", ["project_id"], unique=False
    )
    op.create_index(op.f("ix_requirements_run_id"), "requirements", ["run_id"], unique=False)
    op.create_table(
        "requirement_evidence",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("requirement_id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("page_start", sa.Integer(), nullable=False),
        sa.Column("page_end", sa.Integer(), nullable=False),
        sa.Column("pagination_fidelity", sa.String(length=20), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_requirement_evidence_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_requirement_evidence_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["requirement_id"],
            ["requirements.id"],
            name=op.f("fk_requirement_evidence_requirement_id_requirements"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_requirement_evidence")),
    )
    op.create_index(
        "ix_requirement_evidence_document", "requirement_evidence", ["document_id"], unique=False
    )
    op.create_index(
        op.f("ix_requirement_evidence_organization_id"),
        "requirement_evidence",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_requirement_evidence_requirement",
        "requirement_evidence",
        ["requirement_id"],
        unique=False,
    )


def downgrade() -> None:
    """Destructive, and not recoverable from anything else in the schema.

    Dropping these tables discards every extracted requirement *and every
    human approval decision made about them*. Nothing downstream can
    reconstruct a review. A deployment that runs this is choosing to redo
    that work.
    """
    op.drop_index("ix_requirement_evidence_requirement", table_name="requirement_evidence")
    op.drop_index(
        op.f("ix_requirement_evidence_organization_id"), table_name="requirement_evidence"
    )
    op.drop_index("ix_requirement_evidence_document", table_name="requirement_evidence")
    op.drop_table("requirement_evidence")
    op.drop_index(op.f("ix_requirements_run_id"), table_name="requirements")
    op.drop_index(op.f("ix_requirements_project_id"), table_name="requirements")
    op.drop_index(op.f("ix_requirements_organization_id"), table_name="requirements")
    op.drop_index("ix_requirement_project_status", table_name="requirements")
    op.drop_index("ix_requirement_project_ref", table_name="requirements")
    op.drop_table("requirements")
    op.drop_index(op.f("ix_requirement_runs_project_id"), table_name="requirement_runs")
    op.drop_index(op.f("ix_requirement_runs_organization_id"), table_name="requirement_runs")
    op.drop_index("ix_requirement_run_project", table_name="requirement_runs")
    op.drop_table("requirement_runs")
