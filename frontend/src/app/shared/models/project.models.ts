/** Mirrors backend/app/schemas/project.py. */

export type ProjectStatus = 'draft' | 'active' | 'archived';
export type ProjectRole = 'maintainer' | 'contributor' | 'viewer';

export const PROJECT_STATUSES: readonly ProjectStatus[] = [
  'draft',
  'active',
  'archived',
];

export interface ProjectMember {
  readonly user_id: string;
  readonly email: string;
  readonly full_name: string;
  readonly role: ProjectRole;
}

export interface ProjectSettings {
  readonly tech_stack: Record<string, unknown>;
  readonly llm_preferences: Record<string, unknown>;
}

export interface ProjectSummary {
  readonly id: string;
  readonly name: string;
  readonly slug: string;
  readonly description: string | null;
  readonly status: ProjectStatus;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface Project extends ProjectSummary {
  readonly organization_id: string;
  readonly created_by_id: string;
  readonly settings: ProjectSettings | null;
  readonly members: readonly ProjectMember[];
}

export interface ProjectListResponse {
  readonly items: readonly ProjectSummary[];
  readonly total: number;
  readonly limit: number;
  readonly offset: number;
}

export interface ProjectCreateRequest {
  readonly name: string;
  readonly description?: string | null;
  readonly slug?: string;
  readonly status?: ProjectStatus;
  readonly tech_stack?: Record<string, unknown>;
  readonly llm_preferences?: Record<string, unknown>;
}

export interface ProjectUpdateRequest {
  readonly name?: string;
  readonly description?: string | null;
  readonly status?: ProjectStatus;
  readonly tech_stack?: Record<string, unknown>;
  readonly llm_preferences?: Record<string, unknown>;
}

export interface ProjectListQuery {
  readonly status?: ProjectStatus | null;
  readonly search?: string | null;
  readonly limit?: number;
  readonly offset?: number;
}

/**
 * Phase 2 dashboard counters. Only what exists is reported — document and
 * token counters arrive with the phases that produce them, rather than being
 * rendered as zeros that look like real data.
 */
export interface DashboardStats {
  readonly total_projects: number;
  readonly active_projects: number;
  readonly draft_projects: number;
  readonly archived_projects: number;
  readonly organization_members: number;
}
