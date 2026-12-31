/**
 * Mirrors backend/app/schemas/findings.py.
 *
 * Hand-written like the rest of the models for now; Phase 10 replaces these
 * with types generated from the OpenAPI document so they cannot drift.
 *
 * The shape to understand first is {@link Anchor}. A finding arrives
 * already joined to the requirements it is about, by identifier, with the
 * display reference taken from the requirement record rather than from
 * whatever the model wrote. The UI therefore cannot render an unanchored
 * finding, because the API cannot produce one — see ADR-0017.
 */

import type { PaginationFidelity } from "@models/requirements.models";

/** Starting an analysis run. Spends model calls, so it is separate. */
export const REQUIREMENT_ANALYSE = "requirement:analyse";

/**
 * What sort of problem this is.
 *
 * Not four flavours of one thing: each makes a different claim and is
 * checked differently. A `conflict` asserts what two requirements say and
 * must quote them; a `gap` asserts an absence and has nothing to quote.
 */
export type FindingKind = "gap" | "ambiguity" | "conflict" | "risk";

/** `unknown` is a real answer, not a missing one. */
export type FindingSeverity =
  | "critical"
  | "high"
  | "medium"
  | "low"
  | "unknown";

export type FindingStatus = "open" | "accepted" | "dismissed";

export type QuestionStatus = "open" | "answered" | "promoted" | "dismissed";

export type AnalysisRunStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "partial"
  | "failed";

/** One requirement a finding is about. */
export interface Anchor {
  readonly requirement_id: string;
  /** Read back from the requirement record, never from the model's reply. */
  readonly external_ref: string | null;
}

export interface Finding {
  readonly id: string;
  readonly run_id: string;
  readonly ordinal: number;
  readonly kind: FindingKind;
  readonly severity: FindingSeverity;
  readonly title: string;
  readonly detail: string;
  readonly recommendation: string | null;
  /** The subject area a gap claims something is missing from. */
  readonly scope: string | null;
  readonly category: string | null;
  readonly status: FindingStatus;
  readonly reviewed_at: string | null;
  readonly review_note: string | null;

  readonly document_id: string | null;
  readonly page_start: number | null;
  readonly page_end: number | null;
  readonly pagination_fidelity: PaginationFidelity | null;
  readonly char_start: number | null;
  readonly char_end: number | null;
  /** The document's own words. Null for a gap or a risk. */
  readonly quote: string | null;
  /** Whether a checked span backs this finding. */
  readonly is_grounded: boolean;

  readonly anchors: readonly Anchor[];
}

export interface FindingList {
  readonly items: readonly Finding[];
  readonly total: number;
  readonly counts_by_kind: Readonly<Record<string, number>>;
  readonly counts_by_status: Readonly<Record<string, number>>;
}

export interface ClarificationQuestion {
  readonly id: string;
  readonly run_id: string;
  readonly ordinal: number;
  readonly question: string;
  readonly why_it_matters: string | null;
  /** Often null: the best questions are about what the documents omit. */
  readonly requirement_id: string | null;
  readonly status: QuestionStatus;
  readonly answer: string | null;
  readonly answered_at: string | null;
  /** Set once someone turned the answer into a requirement. */
  readonly promoted_requirement_id: string | null;
}

export interface QuestionList {
  readonly items: readonly ClarificationQuestion[];
  readonly total: number;
  readonly counts: Readonly<Record<string, number>>;
}

export interface AnalysisRun {
  readonly id: string;
  readonly project_id: string;
  /** The extraction run whose requirements were analysed. */
  readonly requirement_run_id: string;
  readonly status: AnalysisRunStatus;
  readonly used_gap_agent: boolean;
  readonly used_risk_agent: boolean;
  readonly model_id: string | null;
  readonly prompt_versions: Readonly<Record<string, string>>;
  readonly requirement_count: number;
  readonly finding_count: number;
  readonly question_count: number;
  /**
   * Findings refused because they named a requirement that does not exist,
   * or quoted wording no page contains. The guard's visible output — a UI
   * that hides it hides the guard.
   */
  readonly unanchored_count: number;
  readonly error_message: string | null;
  readonly started_at: string | null;
  readonly finished_at: string | null;
  readonly created_at: string;
}

export interface AnalysisRunList {
  readonly items: readonly AnalysisRun[];
}

export interface StartAnalysisResponse {
  readonly run: AnalysisRun;
  /** False when the job was recorded but never reached the broker. */
  readonly queued: boolean;
}

/** A run that is still going, so the UI knows to keep polling. */
export function analysisIsPending(run: AnalysisRun): boolean {
  return run.status === "queued" || run.status === "running";
}

const KIND_LABELS: Readonly<Record<FindingKind, string>> = {
  gap: "Gap",
  ambiguity: "Ambiguity",
  conflict: "Conflict",
  risk: "Risk",
};

export function findingKindLabel(kind: FindingKind): string {
  return KIND_LABELS[kind] ?? kind;
}

const SEVERITY_LABELS: Readonly<Record<FindingSeverity, string>> = {
  critical: "Critical",
  high: "High",
  medium: "Medium",
  low: "Low",
  unknown: "Severity not assessed",
};

export function severityLabel(severity: FindingSeverity): string {
  return SEVERITY_LABELS[severity] ?? severity;
}

/**
 * How this finding is anchored, in words.
 *
 * Every finding is anchored to something — that is the rule the phase
 * turns on — so this always returns a sentence. A reviewer should never
 * have to work out whether a claim was checked.
 *
 * Unnumbered requirements are **counted**, not dropped. A document does
 * not always number what it asks for, and a conflict between `REQ-010`
 * and an unnumbered sentence is a conflict between two requirements. A
 * label reading "About REQ-010" would quietly understate what the finding
 * claims — a live run produced exactly that before this counted them.
 */
export function anchorLabel(finding: Finding): string {
  const named = finding.anchors
    .map((anchor) => anchor.external_ref)
    .filter((ref): ref is string => ref !== null && ref.trim() !== "");
  const unnamed = finding.anchors.length - named.length;
  const plural = unnamed === 1 ? "" : "s";

  if (named.length > 0 && unnamed > 0) {
    return `About ${named.join(", ")} and ${unnamed} unnumbered requirement${plural}`;
  }
  if (named.length > 0) {
    return `About ${named.join(", ")}`;
  }
  if (unnamed > 0) {
    return `About ${unnamed} unnumbered requirement${plural}`;
  }
  return `About ${finding.scope ?? "this project"}`;
}

/** "p. 4", with the same wording citations use. See ADR-0009. */
export function findingPageLabel(finding: Finding): string | null {
  if (finding.page_start === null) {
    return null;
  }
  const range =
    finding.page_end === null || finding.page_start === finding.page_end
      ? `p. ${finding.page_start}`
      : `pp. ${finding.page_start}-${finding.page_end}`;

  if (finding.pagination_fidelity === "exact") {
    return range;
  }
  if (finding.pagination_fidelity === "approximate") {
    return `about ${range}`;
  }
  return "no page numbering";
}

/**
 * A one-line account of what an analysis run did.
 *
 * Says `unanchored_count` out loud. A run that produced several refused
 * findings is a run whose surviving findings deserve more scepticism, and
 * hiding that number would make the guard invisible exactly when it
 * mattered.
 */
export function analysisSummary(run: AnalysisRun): string {
  if (run.status === "queued") {
    return "Queued.";
  }
  if (run.status === "running") {
    return `Analysing ${run.requirement_count} requirement${run.requirement_count === 1 ? "" : "s"}…`;
  }
  if (run.status === "failed") {
    return run.error_message ?? "The analysis did not complete.";
  }

  const parts = [
    `${run.finding_count} finding${run.finding_count === 1 ? "" : "s"} across ${run.requirement_count} requirement${run.requirement_count === 1 ? "" : "s"}`,
  ];
  if (run.question_count > 0) {
    parts.push(
      `${run.question_count} open question${run.question_count === 1 ? "" : "s"}`,
    );
  }
  if (run.unanchored_count > 0) {
    parts.push(
      `${run.unanchored_count} finding${run.unanchored_count === 1 ? "" : "s"} discarded as unanchored`,
    );
  }
  return `${parts.join(" · ")}.`;
}
