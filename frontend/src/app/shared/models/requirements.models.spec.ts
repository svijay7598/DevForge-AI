import { describe, expect, it } from "vitest";

import {
  Evidence,
  ExtractionRun,
  Requirement,
  canApprove,
  isHumanSourced,
  isUnresolved,
  kindLabel,
  pageLabel,
  runIsPending,
  runSummary,
  sourceLabel,
  wasCarriedForward,
  wasEdited,
} from "./requirements.models";

const EVIDENCE: Evidence = {
  document_id: "d1",
  page_start: 2,
  page_end: 2,
  pagination_fidelity: "exact",
  char_start: 40,
  char_end: 103,
  quote: "REQ-010 The refund window shall be thirty calendar days.",
};

function requirement(overrides: Partial<Requirement> = {}): Requirement {
  return {
    id: "r1",
    run_id: "run1",
    ordinal: 1,
    external_ref: "REQ-010",
    statement: "The refund window shall be thirty calendar days.",
    original_statement: "The refund window shall be thirty calendar days.",
    kind: "functional",
    category: null,
    priority: "must",
    status: "proposed",
    source_engine: "both",
    confidence: 0.9,
    acceptance_criteria: [],
    dependencies: [],
    unresolved_reason: null,
    reviewed_at: null,
    review_note: null,
    carried_from_id: null,
    edited_at: null,
    evidence: [EVIDENCE],
    ...overrides,
  };
}

function run(overrides: Partial<ExtractionRun> = {}): ExtractionRun {
  return {
    id: "run1",
    project_id: "p1",
    status: "succeeded",
    used_model: true,
    used_rules: true,
    model_id: "google:gemini-2.0-flash",
    prompt_versions: { brd_extraction: "brd_extraction.v1" },
    document_count: 1,
    requirement_count: 20,
    unresolved_count: 0,
    ungrounded_count: 0,
    error_message: null,
    started_at: "2026-01-01T00:00:00Z",
    finished_at: "2026-01-01T00:01:00Z",
    created_at: "2026-01-01T00:00:00Z",
    brd_profile: {},
    ...overrides,
  };
}

describe("requirement state", () => {
  it("treats only the unresolved status as an open question", () => {
    expect(isUnresolved(requirement({ status: "unresolved" }))).toBe(true);
    expect(isUnresolved(requirement({ status: "proposed" }))).toBe(false);
    expect(isUnresolved(requirement({ status: "rejected" }))).toBe(false);
  });

  it("refuses approval of an unresolved entry", () => {
    /**
     * The point of recording an unresolved entry is that nobody can sign it
     * off as something the documents said. If it were approvable, later
     * phases would generate from an invention.
     */
    const open = requirement({
      status: "unresolved",
      unresolved_reason: "The quote was not found in any page.",
      evidence: [],
    });

    expect(canApprove(open)).toBe(false);
  });

  it("refuses approval when nothing supports the statement", () => {
    expect(canApprove(requirement({ evidence: [] }))).toBe(false);
  });

  it("allows approval of a grounded proposal", () => {
    expect(canApprove(requirement())).toBe(true);
  });

  it("allows approval of a promoted answer despite its empty evidence", () => {
    /**
     * A named person asserted it. That is provenance of a different kind
     * rather than an absence of it, and the server-side rule agrees — see
     * ADR-0017.
     */
    const promoted = requirement({ source_engine: "human", evidence: [] });

    expect(isHumanSourced(promoted)).toBe(true);
    expect(canApprove(promoted)).toBe(true);
  });

  it("still refuses an unresolved entry even when a person asserted it", () => {
    const open = requirement({
      source_engine: "human",
      status: "unresolved",
      evidence: [],
    });

    expect(canApprove(open)).toBe(false);
  });

  it("notices a decision inherited from an earlier run", () => {
    expect(wasCarriedForward(requirement())).toBe(false);
    expect(wasCarriedForward(requirement({ carried_from_id: "r0" }))).toBe(
      true,
    );
  });

  it("notices an edit by comparing against the original", () => {
    expect(wasEdited(requirement())).toBe(false);
    expect(
      wasEdited(
        requirement({ statement: "Refunds are allowed for thirty days." }),
      ),
    ).toBe(true);
  });

  it("ignores whitespace-only differences when deciding an edit", () => {
    expect(wasEdited(requirement({ statement: "  the same  " , original_statement: "the same" }))).toBe(
      false,
    );
  });
});

describe("labels", () => {
  it("spells out the kind rather than showing the enum", () => {
    expect(kindLabel("non_functional")).toBe("Non-functional");
    expect(kindLabel("unknown")).toBe("Unclassified");
  });

  it("names the engine that found a requirement", () => {
    expect(sourceLabel("rule")).toContain("rules");
    expect(sourceLabel("model")).toContain("agent");
    expect(sourceLabel("both")).toContain("both");
  });
});

describe("pageLabel", () => {
  it("gives a single page or a range", () => {
    expect(pageLabel(EVIDENCE)).toBe("p. 2");
    expect(pageLabel({ ...EVIDENCE, page_end: 3 })).toBe("pp. 2-3");
  });

  it("hedges a page number it cannot stand behind", () => {
    /**
     * ADR-0009: a page number presented with more confidence than it
     * deserves is worse than none, because a reader who goes to check and
     * finds nothing stops trusting every citation on the screen.
     */
    expect(pageLabel({ ...EVIDENCE, pagination_fidelity: "approximate" })).toBe(
      "about p. 2",
    );
    expect(pageLabel({ ...EVIDENCE, pagination_fidelity: "none" })).toBe(
      "no page numbering",
    );
  });
});

describe("run state", () => {
  it("knows which runs are still going", () => {
    expect(runIsPending(run({ status: "queued" }))).toBe(true);
    expect(runIsPending(run({ status: "running" }))).toBe(true);
    expect(runIsPending(run({ status: "succeeded" }))).toBe(false);
    expect(runIsPending(run({ status: "partial" }))).toBe(false);
    expect(runIsPending(run({ status: "failed" }))).toBe(false);
  });

  it("says plainly when no model read the prose", () => {
    /**
     * Credential-free is a supported configuration, not a fault — but a
     * reader looking at a short list must be told why it is short, or they
     * will read the absence of a requirement as the document not having
     * one.
     */
    const summary = runSummary(
      run({ used_model: false, model_id: null, requirement_count: 20 }),
    );

    expect(summary).toContain("rules only");
    expect(summary).toContain("no model was configured");
  });

  it("reports proposals that could not be found in the documents", () => {
    const summary = runSummary(run({ ungrounded_count: 2, unresolved_count: 2 }));

    expect(summary).toContain("2 unresolved");
    expect(summary).toContain("could not be found");
  });

  it("surfaces the failure message rather than a generic one", () => {
    expect(
      runSummary(run({ status: "failed", error_message: "No documents." })),
    ).toBe("No documents.");
  });

  it("falls back when a failed run recorded no reason", () => {
    expect(runSummary(run({ status: "failed", error_message: null }))).toBe(
      "The run failed.",
    );
  });

  it("counts a single requirement in the singular", () => {
    expect(runSummary(run({ requirement_count: 1 }))).toContain(
      "1 requirement from",
    );
  });
});
