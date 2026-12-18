"""SQLAlchemy ORM models.

Importing this package registers every table on ``Base.metadata``, which is
what makes Alembic autogenerate — and therefore the CI drift check — correct.
Every new model module must be imported here.
"""

from app.models.audit import AuditLog
from app.models.enums import (
    ORG_ROLE_PERMISSIONS,
    PROJECT_ROLE_PERMISSIONS,
    OrganizationRole,
    Permission,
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
    "Organization",
    "OrganizationMember",
    "OrganizationRole",
    "Permission",
    "Project",
    "ProjectMember",
    "ProjectRole",
    "ProjectSettings",
    "ProjectStatus",
    "RefreshToken",
    "User",
]
