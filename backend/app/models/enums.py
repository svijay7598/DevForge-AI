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

    # Retrieval chat (Phase 4)
    #: Reading a conversation and its citations. Granted wherever document
    #: reading is: if you may read the document, you may read what was said
    #: about it.
    RAG_READ = "rag:read"
    #: Asking a question. Separated from RAG_READ because it is the one
    #: action in the product that spends money on someone else's behalf —
    #: every question is a model call against the organisation's quota.
    #: Viewers therefore read conversations but do not start them.
    RAG_QUERY = "rag:query"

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
            Permission.RAG_READ,
            Permission.RAG_QUERY,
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
            Permission.RAG_READ,
            Permission.RAG_QUERY,
        }
    ),
    OrganizationRole.VIEWER: frozenset(
        {
            Permission.ORG_READ,
            Permission.PROJECT_READ,
            Permission.DOCUMENT_READ,
            Permission.RAG_READ,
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
            Permission.RAG_READ,
            Permission.RAG_QUERY,
        }
    ),
    ProjectRole.CONTRIBUTOR: frozenset(
        {
            Permission.PROJECT_READ,
            Permission.PROJECT_UPDATE,
            Permission.DOCUMENT_UPLOAD,
            Permission.DOCUMENT_READ,
            Permission.RAG_READ,
            Permission.RAG_QUERY,
        }
    ),
    ProjectRole.VIEWER: frozenset(
        {
            Permission.PROJECT_READ,
            Permission.DOCUMENT_READ,
            Permission.RAG_READ,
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


class TaskRole(StrEnum):
    """What an LLM call is *for*, which is how a model gets chosen.

    Routing is by role, never by model name, so no agent ever hardcodes a
    provider and the mapping stays data rather than code. ``FAST`` versus
    ``REASONING`` is too coarse once there are twelve agents with different
    cost and quality profiles.
    """

    EXTRACTION = "extraction"
    CLASSIFICATION = "classification"
    LONG_CONTEXT = "long_context"
    REASONING = "reasoning"
    CODE_GENERATION = "code_generation"
    CRITIQUE = "critique"
    #: Answering a retrieval-augmented question. Needs to follow instructions
    #: about grounding more than it needs raw reasoning power.
    RAG_ANSWER = "rag_answer"


class LlmCallStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ChunkStatus(StrEnum):
    """Where a document is in the embedding pipeline."""

    PENDING = "pending"
    CHUNKING = "chunking"
    EMBEDDING = "embedding"
    INDEXED = "indexed"
    FAILED = "failed"


class RagAnswerStatus(StrEnum):
    """How an answer turned out.

    ``INSUFFICIENT_EVIDENCE`` is a first-class outcome rather than an error.
    The alternative — answering anyway from the model's own knowledge — is
    how a requirements tool starts inventing requirements, which Phase 6
    explicitly must not do. Better to say nothing was found.
    """

    ANSWERED = "answered"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    FAILED = "failed"


class CitationSupport(StrEnum):
    """Whether a cited passage actually says what the claim citing it says.

    ``UNCHECKED`` is not a failure mode, it is the honest default, and it
    covers two ordinary situations: a claim with nothing comparable in it,
    and an answer that cited nothing at all -- where every retrieved passage
    is recorded so a reader can check the answer, which is explicitly *not*
    a claim that any of them supports it.

    The asymmetry is deliberate. A wrong ``UNSUPPORTED`` on a correct answer
    costs more than a missing one, because a reader who sees one false alarm
    stops believing the rest of them.
    """

    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    UNCHECKED = "unchecked"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
