"""Data access. The only layer that builds queries."""

from app.repositories.audit_repository import AuditRepository
from app.repositories.base import Repository, TenantScopedRepository
from app.repositories.document_repository import (
    DocumentPageRepository,
    DocumentProcessingJobRepository,
    DocumentRepository,
)
from app.repositories.identity_repository import (
    OrganizationMemberRepository,
    OrganizationRepository,
    RefreshTokenRepository,
    UserRepository,
)
from app.repositories.project_repository import (
    ProjectMemberRepository,
    ProjectRepository,
    ProjectSettingsRepository,
)

__all__ = [
    "AuditRepository",
    "DocumentPageRepository",
    "DocumentProcessingJobRepository",
    "DocumentRepository",
    "OrganizationMemberRepository",
    "OrganizationRepository",
    "ProjectMemberRepository",
    "ProjectRepository",
    "ProjectSettingsRepository",
    "RefreshTokenRepository",
    "Repository",
    "TenantScopedRepository",
    "UserRepository",
]
