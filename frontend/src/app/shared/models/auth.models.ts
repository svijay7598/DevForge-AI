/**
 * Mirrors backend/app/schemas/auth.py.
 *
 * Hand-written for now. Phase 10 adds OpenAPI → TypeScript generation, at
 * which point these are replaced by generated types so they cannot drift.
 */

export type OrganizationRole = 'owner' | 'admin' | 'member' | 'viewer';

export interface TokenResponse {
  readonly access_token: string;
  readonly refresh_token: string;
  readonly token_type: string;
  /** ISO-8601 expiry of the *access* token. */
  readonly expires_at: string;
}

export interface OrganizationSummary {
  readonly id: string;
  readonly name: string;
  readonly slug: string;
  readonly role: OrganizationRole;
}

export interface CurrentUser {
  readonly id: string;
  readonly email: string;
  readonly full_name: string;
  readonly is_active: boolean;
  readonly last_login_at: string | null;
  readonly created_at: string;
  readonly organizations: readonly OrganizationSummary[];
  readonly active_organization_id: string | null;
  /**
   * What the server says this user may do, right now, in the active
   * organization. Used to decide what to *render* — never to decide what is
   * allowed. Every endpoint re-checks.
   */
  readonly permissions: readonly string[];
}

export interface LoginRequest {
  readonly email: string;
  readonly password: string;
}

export interface RegisterRequest {
  readonly email: string;
  readonly password: string;
  readonly full_name: string;
  readonly organization_name: string;
}

/** Kept in sync with backend/app/schemas/auth.py::MIN_PASSWORD_LENGTH. */
export const MIN_PASSWORD_LENGTH = 12;
