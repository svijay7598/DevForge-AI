import { describe, expect, it } from "vitest";

import {
  AnalysisRun,
  Finding,
  analysisIsPending,
  analysisSummary,
  anchorLabel,
  findingKindLabel,
  findingPageLabel,
  severityLabel,
} from "./findings.models";

function finding(overrides: Partial<Finding> = {}): Finding {
  return {
    id: "f1",
    run_id: "a1",
    ordinal: 0,
    kind: "conflict",
    severity: "high",
    title: "Refund destination and partial refunds are in tension",
    detail: "One fixes the destination; the other permits any amount.",
    recommendation: null,
    scope: null,
    category: null,
    status: "open",
    reviewed_at: null,
    review_note: null,
    document_id: "d1",
    page_start: 2,
    page_end: 2,
    pagination_fidelity: "exact",
    char_start: 40,
    char_end: 96,
    quote: "REQ-010 The refund window shall be thirty calendar days.",
    is_grounded: true,
    anchors: [
      { requirement_id: "r1", external_ref: "REQ-010" },
      { requirement_id: "r2", external_ref: "REQ-011" },
    ],
    ...overrides,
  };
}

function run(overrides: Partial<AnalysisRun> = {}): AnalysisRun {
  return {
    id: "a1",
    project_id: "p1",
    requirement_run_id: "run1",
    status: "succeeded",
    used_gap_agent: true,
    used_risk_agent: true,
    model_id: "stub:test",
    prompt_versions: {},
    requirement_count: 26,
    finding_count: 4,
    question_count: 0,
    unanchored_count: 0,
    error_message: null,
    started_at: "2026-01-01T00:00:00Z",
    finished_at: "2026-01-01T00:00:30Z",
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("anchorLabel", () => {
  it("names the requirements a finding is about", () => {
    expect(anchorLabel(finding())).toBe("About REQ-010, REQ-011");
  });

  it("counts unnumbered requirements rather than showing their identifiers", () => {
    /** "About 4f50738…" is provenance nobody can act on. */
    const unnumbered = finding({
      anchors: [
        { requirement_id: "r1", external_ref: null },
        { requirement_id: "r2", external_ref: "   " },
      ],
    });

    expect(anchorLabel(unnumbered)).toBe("About 2 unnumbered requirements");
  });

  it("counts unnumbered requirements alongside the ones it can name", () => {
    /**
     * A live run produced "About REQ-010" for a conflict between REQ-010
     * and an unnumbered sentence. The finding claimed more than the label
     * did, which is the understatement this phase is least able to afford.
     */
    const mixed = finding({
      anchors: [
        { requirement_id: "r1", external_ref: "REQ-010" },
        { requirement_id: "r2", external_ref: null },
      ],
    });

    expect(anchorLabel(mixed)).toBe(
      "About REQ-010 and 1 unnumbered requirement",
    );
  });

  it("falls back to the scope for a gap that names no requirement", () => {
    const gap = finding({ kind: "gap", anchors: [], scope: "security" });

    expect(anchorLabel(gap)).toBe("About security");
  });

  it("always says something, because every finding is anchored to something", () => {
    expect(anchorLabel(finding({ anchors: [], scope: null }))).toBe(
      "About this project",
    );
  });
});

describe("findingPageLabel", () => {
  it("gives a page for a finding that carries a verified quote", () => {
    expect(findingPageLabel(finding())).toBe("p. 2");
  });

  it("gives nothing for a finding with no quote", () => {
    const gap = finding({ kind: "gap", quote: null, page_start: null });

    expect(findingPageLabel(gap)).toBeNull();
  });

  it("says an approximate page number out loud", () => {
    /** ADR-0009: a page number trusted more than it deserves is worse
     * than no page number at all. */
    expect(
      findingPageLabel(finding({ pagination_fidelity: "approximate" })),
    ).toBe("about p. 2");
  });

  it("refuses to render a number when there is no pagination", () => {
    expect(findingPageLabel(finding({ pagination_fidelity: "none" }))).toBe(
      "no page numbering",
    );
  });

  it("gives a range when a finding spans pages", () => {
    expect(findingPageLabel(finding({ page_end: 3 }))).toBe("pp. 2-3");
  });
});

describe("labels", () => {
  it("names each kind", () => {
    expect(findingKindLabel("gap")).toBe("Gap");
    expect(findingKindLabel("risk")).toBe("Risk");
  });

  it("says an unassessed severity rather than implying a low one", () => {
    expect(severityLabel("unknown")).toBe("Severity not assessed");
    expect(severityLabel("critical")).toBe("Critical");
  });
});

describe("analysisSummary", () => {
  it("reports what the run produced", () => {
    expect(analysisSummary(run())).toBe(
      "4 findings across 26 requirements.",
    );
  });

  it("says how many findings were discarded as unanchored", () => {
    /** A UI that hides the count hides the guard. */
    expect(analysisSummary(run({ unanchored_count: 3 }))).toContain(
      "3 findings discarded as unanchored",
    );
  });

  it("counts open questions", () => {
    expect(analysisSummary(run({ question_count: 1 }))).toContain(
      "1 open question",
    );
  });

  it("gives the failure message rather than a count of nothing", () => {
    const failed = run({
      status: "failed",
      finding_count: 0,
      error_message: "No reasoning model is configured.",
    });

    expect(analysisSummary(failed)).toBe("No reasoning model is configured.");
  });

  it("says a run is still going", () => {
    expect(analysisIsPending(run({ status: "running" }))).toBe(true);
    expect(analysisIsPending(run({ status: "queued" }))).toBe(true);
    expect(analysisIsPending(run())).toBe(false);
    expect(analysisSummary(run({ status: "running" }))).toContain(
      "Analysing 26 requirements",
    );
  });

  it("uses singular wording for one of anything", () => {
    const single = run({
      finding_count: 1,
      requirement_count: 1,
      unanchored_count: 1,
    });

    expect(analysisSummary(single)).toBe(
      "1 finding across 1 requirement · 1 finding discarded as unanchored.",
    );
  });
});
