"""SQLAlchemy ORM models.

Importing this package registers every table on ``Base.metadata``, which is
what makes Alembic autogenerate — and therefore the CI drift check — correct.
Every new model module must be imported here.
"""

from app.models.audit import AuditLog
from app.models.document import (
    Document,
    DocumentPage,
    DocumentProcessingJob,
)
from app.models.enums import (
    ORG_ROLE_PERMISSIONS,
    PROJECT_ROLE_PERMISSIONS,
    ChunkStatus,
    DocumentKind,
    DocumentStatus,
    LlmCallStatus,
    MessageRole,
    OrganizationRole,
    PaginationFidelity,
    Permission,
    ProcessingJobStatus,
    ProjectRole,
    ProjectStatus,
    RagAnswerStatus,
    RequirementKind,
    RequirementPriority,
    RequirementRunStatus,
    RequirementSource,
    RequirementStatus,
    TaskRole,
)
from app.models.identity import (
    Organization,
    OrganizationMember,
    RefreshToken,
    User,
)
from app.models.project import Project, ProjectMember, ProjectSettings
from app.models.rag import (
    EMBEDDING_DIMENSIONS,
    DocumentChunk,
    LlmUsage,
    RagCitation,
    RagConversation,
    RagMessage,
)
from app.models.requirement import (
    Requirement,
    RequirementEvidence,
    RequirementRun,
)

__all__ = [
    "EMBEDDING_DIMENSIONS",
    "ORG_ROLE_PERMISSIONS",
    "PROJECT_ROLE_PERMISSIONS",
    "AuditLog",
    "ChunkStatus",
    "Document",
    "DocumentChunk",
    "DocumentKind",
    "DocumentPage",
    "DocumentProcessingJob",
    "DocumentStatus",
    "LlmCallStatus",
    "LlmUsage",
    "MessageRole",
    "Organization",
    "OrganizationMember",
    "OrganizationRole",
    "PaginationFidelity",
    "Permission",
    "ProcessingJobStatus",
    "Project",
    "ProjectMember",
    "ProjectRole",
    "ProjectSettings",
    "ProjectStatus",
    "RagAnswerStatus",
    "RagCitation",
    "RagConversation",
    "RagMessage",
    "RefreshToken",
    "Requirement",
    "RequirementEvidence",
    "RequirementKind",
    "RequirementPriority",
    "RequirementRun",
    "RequirementRunStatus",
    "RequirementSource",
    "RequirementStatus",
    "TaskRole",
    "User",
]
