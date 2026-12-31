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

    # Retrieval diagnostics (Phase 5c)
    #: Reading how retrieval is configured and what it actually did -- the
    #: chunk boundaries, the per-arm rankings, the fused scores. Owner-only
    #: by construction: OWNER is granted ``frozenset(Permission)`` below and
    #: this member is deliberately absent from every other role's set.
    #:
    #: Separate from RAG_READ because it exposes a different thing. RAG_READ
    #: is "you may read this conversation"; this is "you may see the
    #: machinery", including a probe that spends an embedding call without
    #: producing an answer anyone asked for.
    RAG_INSPECT = "rag:inspect"

    # Requirement intelligence (Phase 6a)
    #: Reading extracted requirements and their provenance.
    REQUIREMENT_READ = "requirement:read"
    #: Starting an extraction run. Separated from reading for the same
    #: reason RAG_QUERY is separated from RAG_READ: a run reads every page
    #: of every document in the project and makes model calls, so it spends
    #: the organisation's money. Viewers read what was extracted; they do
    #: not commission more of it.
    REQUIREMENT_EXTRACT = "requirement:extract"
    #: Approving, rejecting or editing a requirement. This is the human
    #: checkpoint the platform turns on -- an approved requirement is what
    #: later phases generate architecture and code from, so the authority to
    #: grant that approval is its own permission rather than a side effect
    #: of being able to read.
    REQUIREMENT_REVIEW = "requirement:review"

    # Requirement analysis (Phase 6b)
    #: Starting an analysis run over an extracted requirement set -- gap,
    #: ambiguity, conflict and risk findings, and clarification questions.
    #:
    #: Separate from REQUIREMENT_EXTRACT rather than folded into it because
    #: the two spend money on different things and a deployment may well
    #: want one without the other: extraction can run on rules alone with no
    #: model at all, while analysis is reasoning and has no deterministic
    #: fallback. Reading the findings needs only REQUIREMENT_READ; acting on
    #: one needs REQUIREMENT_REVIEW, because accepting a finding is the same
    #: act of judgement as approving a requirement.
    REQUIREMENT_ANALYSE = "requirement:analyse"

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
            Permission.REQUIREMENT_READ,
            Permission.REQUIREMENT_EXTRACT,
            Permission.REQUIREMENT_REVIEW,
            Permission.REQUIREMENT_ANALYSE,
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
            Permission.REQUIREMENT_READ,
            Permission.REQUIREMENT_EXTRACT,
            Permission.REQUIREMENT_REVIEW,
            Permission.REQUIREMENT_ANALYSE,
        }
    ),
    OrganizationRole.VIEWER: frozenset(
        {
            Permission.ORG_READ,
            Permission.PROJECT_READ,
            Permission.DOCUMENT_READ,
            Permission.RAG_READ,
            Permission.REQUIREMENT_READ,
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
            Permission.REQUIREMENT_READ,
            Permission.REQUIREMENT_EXTRACT,
            Permission.REQUIREMENT_REVIEW,
            Permission.REQUIREMENT_ANALYSE,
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
            Permission.REQUIREMENT_READ,
            Permission.REQUIREMENT_EXTRACT,
            Permission.REQUIREMENT_REVIEW,
            Permission.REQUIREMENT_ANALYSE,
        }
    ),
    ProjectRole.VIEWER: frozenset(
        {
            Permission.PROJECT_READ,
            Permission.DOCUMENT_READ,
            Permission.RAG_READ,
            Permission.REQUIREMENT_READ,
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


class RequirementRunStatus(StrEnum):
    """Lifecycle of one extraction pass over a project's documents.

    ``PARTIAL`` is the one worth explaining. A run reads several documents
    and may call two agents; one document failing to yield anything, or one
    agent failing outright, must not discard the requirements the rest of
    the run grounded successfully. The run says so instead of claiming a
    clean success or throwing the work away.
    """

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class RequirementSource(StrEnum):
    """Which engine produced a requirement.

    Recorded per requirement and shown in the UI, because "a rule matched a
    numbered line" and "a model read a paragraph and concluded this" deserve
    different amounts of trust from a reviewer. ``BOTH`` means the two
    engines independently produced the same statement, which is the
    strongest signal available without a human looking.
    """

    RULE = "rule"
    MODEL = "model"
    BOTH = "both"
    #: A person asserted it, by promoting their answer to a clarification
    #: question (Phase 6b). The one case where a requirement exists with no
    #: document behind it, marked so that the distinction survives: a later
    #: phase asking "which of these did a human assert rather than a
    #: document state?" gets an honest answer instead of having to guess.
    #: No extraction path can produce this value.
    HUMAN = "human"


class RequirementKind(StrEnum):
    """What sort of requirement this is.

    ``UNKNOWN`` exists so that classification can decline. A requirement
    filed under the wrong kind is a requirement a reviewer will skim past,
    so guessing is worse than abstaining -- the same reasoning that makes
    ``CitationSupport.UNCHECKED`` an honest answer rather than a failure.
    """

    FUNCTIONAL = "functional"
    NON_FUNCTIONAL = "non_functional"
    BUSINESS_RULE = "business_rule"
    CONSTRAINT = "constraint"
    UNKNOWN = "unknown"


class RequirementPriority(StrEnum):
    """MoSCoW, plus an explicit refusal to guess."""

    MUST = "must"
    SHOULD = "should"
    COULD = "could"
    WONT = "wont"
    UNKNOWN = "unknown"


class RequirementStatus(StrEnum):
    """Where a requirement stands with its human reviewer.

    ``UNRESOLVED`` is the channel ``docs/AGENT_DESIGN.md`` requires on every
    agent output, and it carries the one failure this system must never make
    silently: something was noticed in the documents but could not be stated
    as a grounded requirement. It is listed for a human to settle, not
    dropped and not invented into a confident sentence.
    """

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    UNRESOLVED = "unresolved"


class AnalysisRunStatus(StrEnum):
    """Lifecycle of one analysis pass over an extracted requirement set.

    The same five states extraction uses, and ``PARTIAL`` means the same
    thing: the gap agent failing must not discard the risks the other agent
    found. Two enums rather than one shared because the two runs are free to
    diverge -- analysis will grow a ``superseded`` state when re-analysis
    diffing arrives, and extraction has no use for it.
    """

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class FindingKind(StrEnum):
    """What sort of problem an analysis run is reporting.

    These are not four flavours of the same thing: each makes a different
    claim and so each can be checked differently (see
    ``app/services/anchoring.py``). A ``CONFLICT`` asserts what two
    requirements say and must quote both; a ``GAP`` asserts an absence and
    has nothing to quote.
    """

    GAP = "gap"
    AMBIGUITY = "ambiguity"
    CONFLICT = "conflict"
    RISK = "risk"


class FindingSeverity(StrEnum):
    """How much this matters, with an explicit refusal to guess.

    ``UNKNOWN`` exists for the same reason ``RequirementKind.UNKNOWN`` does.
    A finding filed as ``LOW`` because the model had to pick something is
    worse than one that admits it does not know: the first is skimmed past,
    the second is read.
    """

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNKNOWN = "unknown"


class FindingStatus(StrEnum):
    """Where a finding stands with its human reviewer.

    ``ACCEPTED`` does not mean the problem is fixed -- it means a person
    agrees it is real. Nothing in this phase acts on an accepted finding
    automatically, for the same reason a clarification answer does not
    become a requirement by itself.
    """

    OPEN = "open"
    ACCEPTED = "accepted"
    DISMISSED = "dismissed"


class QuestionStatus(StrEnum):
    """Where a clarification question stands.

    ``PROMOTED`` is a terminal state reachable only from ``ANSWERED``: it
    records that someone turned the answer into a requirement, which is a
    separate and deliberate second action.
    """

    OPEN = "open"
    ANSWERED = "answered"
    PROMOTED = "promoted"
    DISMISSED = "dismissed"
