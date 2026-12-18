/**
 * Mirrors backend/app/schemas/health.py.
 *
 * Hand-written for Phase 1. From Phase 2 these are generated from the
 * backend's OpenAPI document so the two halves cannot drift — the prior
 * project's hand-maintained models were a known source of silent breakage.
 */

export type ComponentStatus = 'ok' | 'degraded' | 'down';

export interface ComponentHealth {
  readonly name: string;
  readonly status: ComponentStatus;
  readonly detail: string | null;
}

export interface LivenessResponse {
  readonly status: string;
  readonly app: string;
  readonly version: string;
  readonly environment: string;
}

export interface ReadinessResponse {
  readonly status: ComponentStatus;
  readonly ready: boolean;
  readonly components: readonly ComponentHealth[];
}

/** RFC 7807 problem+json — the single error shape the API returns. */
export interface ProblemDetail {
  readonly type: string;
  readonly title: string;
  readonly status: number;
  readonly detail: string;
  readonly instance?: string;
  readonly correlation_id?: string;
  readonly errors?: readonly unknown[];
}
