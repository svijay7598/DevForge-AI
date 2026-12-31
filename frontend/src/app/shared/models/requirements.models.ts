/**
 * Mirrors backend/app/schemas/requirements.py.
 *
 * Hand-written like the rest of the models for now; Phase 10 replaces these
 * with types generated from the OpenAPI document so they cannot drift.
 */

/** Reading requirements and their provenance. */
export const REQUIREMENT_READ = "requirement:read";
/** Starting an extraction run. Spends model calls, so it is separate. */
export const REQUIREMENT_EXTRACT = "requirement:extract";
/** Approving, rejecting or editing. The human checkpoint. */
export const REQUIREMENT_REVIEW = "requirement:review";

export type RequirementStatus =
  | "proposed"
  | "approved"
  | "rejected"
  | "unresolved";

export type RequirementKind =
  | "functional"
  | "non_functional"
  | "business_rule"
  | "constraint"
  | "unknown";

export type RequirementPriority =
  | "must"
  | "should"
  | "could"
  | "wont"
  | "unknown";

/**
 * Which engine produced a requirement.
 *
 * `both` is the strongest signal from the documents. `human` is different
 * in kind: it is a clarification answer somebody promoted, so there is no
 * document behind it at all. See ADR-0017.
 */
export type RequirementSource = "rule" | "model" | "both" | "human";

export type RunStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "partial"
  | "failed";

export type PaginationFidelity = "exact" | "approximate" | "none";

/**
 * Where a requirement came from, precisely enough to go and check.
 *
 * `quote` was verified present in the document's page text before the row
 * was written, so it is the document's own words rather than the
 * extractor's rendering of them.
 */
export interface Evidence {
  readonly document_id: string;
  readonly page_start: number;
  readonly page_end: number;
  /** How much the page number can be trusted. See ADR-0009. */
  readonly pagination_fidelity: PaginationFidelity;
  readonly char_start: number;
  readonly char_end: number;
  readonly quote: string;
}

export interface Requirement {
  readonly id: string;
  readonly run_id: string;
  readonly ordinal: number;
  /** The identifier the document used. Null means it did not number this. */
  readonly external_ref: string | null;
  readonly statement: string;
  /** What the extractor produced, kept unchanged through every edit. */
  readonly original_statement: string;
  readonly kind: RequirementKind;
  readonly category: string | null;
  readonly priority: RequirementPriority;
  readonly status: RequirementStatus;
  readonly source_engine: RequirementSource;
  readonly confidence: number | null;
  readonly acceptance_criteria: readonly string[];
  readonly dependencies: readonly string[];
  /** Set whenever `status` is `unresolved`, and only then. */
  readonly unresolved_reason: string | null;
  readonly reviewed_at: string | null;
  readonly review_note: string | null;
  readonly edited_at: string | null;
  /**
   * Set when this inherited its decision from the same sentence in an
   * earlier run. The UI must say "carried forward" rather than present an
   * inherited approval as a fresh one — nobody reviewed this today.
   */
  readonly carried_from_id: string | null;
  readonly evidence: readonly Evidence[];
}

export interface RequirementList {
  readonly items: readonly Requirement[];
  readonly total: number;
  /** Totals per status across the project, not just this page. */
  readonly counts: Readonly<Record<string, number>>;
}

export interface ExtractionRun {
  readonly id: string;
  readonly project_id: string;
  readonly status: RunStatus;
  readonly used_model: boolean;
  readonly used_rules: boolean;
  readonly model_id: string | null;
  readonly prompt_versions: Readonly<Record<string, string>>;
  readonly document_count: number;
  readonly requirement_count: number;
  readonly unresolved_count: number;
  /** Proposals whose supporting quote was not found in any page. */
  readonly ungrounded_count: number;
  readonly error_message: string | null;
  readonly started_at: string | null;
  readonly finished_at: string | null;
  readonly created_at: string;
  readonly brd_profile: Readonly<Record<string, unknown>>;
}

export interface RunList {
  readonly items: readonly ExtractionRun[];
}

export interface StartRunResponse {
  readonly run: ExtractionRun;
  /** False when the job was recorded but never reached the broker. */
  readonly queued: boolean;
}

export interface EditRequirement {
  readonly statement?: string;
  readonly kind?: RequirementKind;
  readonly priority?: RequirementPriority;
  readonly category?: string;
  readonly acceptance_criteria?: readonly string[];
}

/** A run that is still going, so the UI knows to keep polling. */
export function runIsPending(run: ExtractionRun): boolean {
  return run.status === "queued" || run.status === "running";
}

/**
 * Is this an open question rather than a requirement?
 *
 * The distinction the whole feature rests on: an unresolved entry is
 * something the system noticed and could not source, and it must never be
 * presented as though the documents said it.
 */
export function isUnresolved(requirement: Requirement): boolean {
  return requirement.status === "unresolved";
}

/** Has a reviewer changed the wording since extraction? */
export function wasEdited(requirement: Requirement): boolean {
  return requirement.statement.trim() !== requirement.original_statement.trim();
}

/** Did somebody assert this, rather than a document stating it? */
export function isHumanSourced(requirement: Requirement): boolean {
  return requirement.source_engine === "human";
}

/** Was this decision inherited from an earlier run rather than made now? */
export function wasCarriedForward(requirement: Requirement): boolean {
  return requirement.carried_from_id !== null;
}

/**
 * Can this be approved at all?
 *
 * Unresolved entries cannot: nothing in the documents supports them.
 * A promoted clarification answer can, despite having no evidence — a
 * named person asserted it, which is provenance of a different kind rather
 * than an absence of it. Mirrors the server-side rule.
 */
export function canApprove(requirement: Requirement): boolean {
  if (isUnresolved(requirement)) {
    return false;
  }
  return requirement.evidence.length > 0 || isHumanSourced(requirement);
}

const KIND_LABELS: Readonly<Record<RequirementKind, string>> = {
  functional: "Functional",
  non_functional: "Non-functional",
  business_rule: "Business rule",
  constraint: "Constraint",
  unknown: "Unclassified",
};

export function kindLabel(kind: RequirementKind): string {
  return KIND_LABELS[kind] ?? kind;
}

const SOURCE_LABELS: Readonly<Record<RequirementSource, string>> = {
  rule: "Found by rules",
  model: "Found by the agent",
  both: "Found by both",
  human: "Asserted by a person — no document states this",
};

export function sourceLabel(source: RequirementSource): string {
  return SOURCE_LABELS[source] ?? source;
}

/**
 * "p. 4" or "pp. 4-5", with the same wording citations use.
 *
 * `approximate` and `none` are said out loud rather than rendered as a bare
 * number, for the reason ADR-0009 gives: a page number presented with more
 * confidence than it deserves is worse than no page number at all.
 */
export function pageLabel(evidence: Evidence): string {
  const range =
    evidence.page_start === evidence.page_end
      ? `p. ${evidence.page_start}`
      : `pp. ${evidence.page_start}-${evidence.page_end}`;

  if (evidence.pagination_fidelity === "exact") {
    return range;
  }
  if (evidence.pagination_fidelity === "approximate") {
    return `about ${range}`;
  }
  return "no page numbering";
}

/**
 * A one-line account of what a run did, for the status strip.
 *
 * Says plainly when no model read the prose. That is a supported
 * configuration rather than a fault, and a user reading a short list
 * deserves to know which engine produced it.
 */
export function runSummary(run: ExtractionRun): string {
  if (run.status === "queued") {
    return "Queued.";
  }
  if (run.status === "running") {
    return `Reading ${run.document_count} document${run.document_count === 1 ? "" : "s"}…`;
  }
  if (run.status === "failed") {
    return run.error_message ?? "The run failed.";
  }

  const engine = run.used_model
    ? `rules and ${run.model_id ?? "an agent"}`
    : "rules only — no model was configured, so the prose was not read";
  const parts = [
    `${run.requirement_count} requirement${run.requirement_count === 1 ? "" : "s"} from ${engine}`,
  ];
  if (run.unresolved_count > 0) {
    parts.push(`${run.unresolved_count} unresolved`);
  }
  if (run.ungrounded_count > 0) {
    parts.push(
      `${run.ungrounded_count} proposal${run.ungrounded_count === 1 ? "" : "s"} could not be found in the documents`,
    );
  }
  return `${parts.join(" · ")}.`;
}
