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
    DocumentKind,
    DocumentStatus,
    OrganizationRole,
    PaginationFidelity,
    Permission,
    ProcessingJobStatus,
    ProjectRole,
    ProjectStatus,
)
from app.models.identity import (
    Organization,
    OrganizationMember,
    RefreshToken,
    User,
)
from app.models.project import Project, ProjectMember, ProjectSettings

__all__ = [
    "ORG_ROLE_PERMISSIONS",
    "PROJECT_ROLE_PERMISSIONS",
    "AuditLog",
    "Document",
    "DocumentKind",
    "DocumentPage",
    "DocumentProcessingJob",
    "DocumentStatus",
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
    "RefreshToken",
    "User",
]
