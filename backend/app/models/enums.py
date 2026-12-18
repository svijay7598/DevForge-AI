"""Domain enumerations.

Stored as plain strings rather than native PostgreSQL enums: adding a value to
a PG enum takes a lock and needs a migration, and these lists will grow as
phases land.
"""

from __future__ import annotations

from enum import StrEnum


class OrganizationRole(StrEnum):
    """A member's role within an organization."""

    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"
    VIEWER = "viewer"


class ProjectRole(StrEnum):
    """A member's role within a single project."""

    MAINTAINER = "maintainer"
    CONTRIBUTOR = "contributor"
    VIEWER = "viewer"


class ProjectStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    ARCHIVED = "archived"


class Permission(StrEnum):
    """Fine-grained capabilities, granted via roles.

    Checked in the service layer with ``require_permission``. Route guards in
    Angular mirror these for user experience only — they are never the
    enforcement point.
    """

    # Organization
    # ORG_DELETE and ORG_TRANSFER_OWNERSHIP are deliberately owner-only: they
    # are the two actions an administrator must not be able to take against
    # the person who owns the tenant.
    ORG_DELETE = "org:delete"
    ORG_TRANSFER_OWNERSHIP = "org:transfer-ownership"
    ORG_READ = "org:read"
    ORG_UPDATE = "org:update"
    ORG_MEMBER_INVITE = "org:member:invite"
    ORG_MEMBER_REMOVE = "org:member:remove"
    ORG_MEMBER_ROLE_SET = "org:member:role:set"

    # Projects
    PROJECT_CREATE = "project:create"
    PROJECT_READ = "project:read"
    PROJECT_UPDATE = "project:update"
    PROJECT_DELETE = "project:delete"
    PROJECT_MEMBER_MANAGE = "project:member:manage"

    # Documents (Phase 3) — declared now so the matrix has one home
    DOCUMENT_UPLOAD = "document:upload"
    DOCUMENT_READ = "document:read"
    DOCUMENT_DELETE = "document:delete"

    # LLM administration (Phase 10)
    LLM_CONFIGURE = "llm:configure"


#: Capability matrix. Deliberately a plain dict rather than database rows:
#: these are *code* capabilities, and a role gaining a permission should be a
#: reviewable diff, not an UPDATE statement someone ran at 2am.
ORG_ROLE_PERMISSIONS: dict[OrganizationRole, frozenset[Permission]] = {
    OrganizationRole.OWNER: frozenset(Permission),
    OrganizationRole.ADMIN: frozenset(
        {
            Permission.ORG_READ,
            Permission.ORG_UPDATE,
            Permission.ORG_MEMBER_INVITE,
            Permission.ORG_MEMBER_REMOVE,
            Permission.ORG_MEMBER_ROLE_SET,
            Permission.PROJECT_CREATE,
            Permission.PROJECT_READ,
            Permission.PROJECT_UPDATE,
            Permission.PROJECT_DELETE,
            Permission.PROJECT_MEMBER_MANAGE,
            Permission.DOCUMENT_UPLOAD,
            Permission.DOCUMENT_READ,
            Permission.DOCUMENT_DELETE,
            Permission.LLM_CONFIGURE,
        }
    ),
    OrganizationRole.MEMBER: frozenset(
        {
            Permission.ORG_READ,
            Permission.PROJECT_CREATE,
            Permission.PROJECT_READ,
            Permission.PROJECT_UPDATE,
            Permission.DOCUMENT_UPLOAD,
            Permission.DOCUMENT_READ,
        }
    ),
    OrganizationRole.VIEWER: frozenset(
        {
            Permission.ORG_READ,
            Permission.PROJECT_READ,
            Permission.DOCUMENT_READ,
        }
    ),
}

#: Project roles can only ever *narrow* what the organization role allows.
PROJECT_ROLE_PERMISSIONS: dict[ProjectRole, frozenset[Permission]] = {
    ProjectRole.MAINTAINER: frozenset(
        {
            Permission.PROJECT_READ,
            Permission.PROJECT_UPDATE,
            Permission.PROJECT_DELETE,
            Permission.PROJECT_MEMBER_MANAGE,
            Permission.DOCUMENT_UPLOAD,
            Permission.DOCUMENT_READ,
            Permission.DOCUMENT_DELETE,
        }
    ),
    ProjectRole.CONTRIBUTOR: frozenset(
        {
            Permission.PROJECT_READ,
            Permission.PROJECT_UPDATE,
            Permission.DOCUMENT_UPLOAD,
            Permission.DOCUMENT_READ,
        }
    ),
    ProjectRole.VIEWER: frozenset(
        {
            Permission.PROJECT_READ,
            Permission.DOCUMENT_READ,
        }
    ),
}


def permissions_for_org_role(role: OrganizationRole) -> frozenset[Permission]:
    return ORG_ROLE_PERMISSIONS[role]


def permissions_for_project_role(role: ProjectRole) -> frozenset[Permission]:
    return PROJECT_ROLE_PERMISSIONS[role]


class DocumentStatus(StrEnum):
    """Lifecycle of an uploaded document.

    ``PENDING`` means the bytes are stored but nothing has read them yet.
    Extraction happens in a worker, so the API can answer immediately and the
    UI can show progress.
    """

    PENDING = "pending"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class DocumentKind(StrEnum):
    """What the document *is*, as declared by the uploader.

    Not the file format — that is ``content_type``. This is the business
    classification the requirement agents will route on in Phase 6.
    """

    BRD = "brd"
    SRS = "srs"
    FRD = "frd"
    API_SPEC = "api_spec"
    DB_SPEC = "db_spec"
    OTHER = "other"


class PaginationFidelity(StrEnum):
    """How much a page number can be trusted.

    This exists because every citation in Phases 4-6 points at a page, and a
    page number that was invented is worse than no page number at all.

    * ``EXACT`` — the format stores pages and the extractor read them. PDF.
    * ``APPROXIMATE`` — the format has no pages, but the author left explicit
      page breaks and we numbered the blocks between them. DOCX.
    * ``NONE`` — the format has no pagination concept whatsoever. Plain text
      and Markdown. The whole document is page 1 and callers must not imply
      otherwise.
    """

    EXACT = "exact"
    APPROXIMATE = "approximate"
    NONE = "none"


class ProcessingJobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
