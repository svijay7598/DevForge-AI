import { provideHttpClient } from "@angular/common/http";
import {
  HttpTestingController,
  provideHttpClientTesting,
} from "@angular/common/http/testing";
import { provideZonelessChangeDetection } from "@angular/core";
import { ComponentFixture, TestBed } from "@angular/core/testing";
import { provideRouter } from "@angular/router";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { AuthService } from "@core/services/auth.service";
import {
  AnalysisRun,
  ClarificationQuestion,
  Finding,
  REQUIREMENT_ANALYSE,
} from "@models/findings.models";
import {
  ExtractionRun,
  REQUIREMENT_EXTRACT,
  REQUIREMENT_REVIEW,
  Requirement,
} from "@models/requirements.models";
import { RequirementsComponent } from "./requirements.component";

class FakeAuthService {
  private granted = new Set<string>();
  readonly user = () => null;
  readonly activeOrganization = () => null;
  grant(...permissions: string[]): void {
    this.granted = new Set(permissions);
  }
  can(permission: string): boolean {
    return this.granted.has(permission);
  }
  token(): string | null {
    return null;
  }
}

const tick = (): Promise<void> =>
  new Promise((resolve) => setTimeout(resolve, 0));

const RUN: ExtractionRun = {
  id: "run1",
  project_id: "p1",
  status: "succeeded",
  used_model: false,
  used_rules: true,
  model_id: null,
  prompt_versions: {},
  document_count: 1,
  requirement_count: 2,
  unresolved_count: 1,
  ungrounded_count: 1,
  error_message: null,
  started_at: "2026-01-01T00:00:00Z",
  finished_at: "2026-01-01T00:00:30Z",
  created_at: "2026-01-01T00:00:00Z",
  brd_profile: { objectives: ["Reduce refund disputes."] },
};

const GROUNDED: Requirement = {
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
  source_engine: "rule",
  confidence: null,
  acceptance_criteria: ["A refund requested on day 31 is declined."],
  dependencies: [],
  unresolved_reason: null,
  reviewed_at: null,
  review_note: null,
  edited_at: null,
  carried_from_id: null,
  evidence: [
    {
      document_id: "d1",
      page_start: 2,
      page_end: 2,
      pagination_fidelity: "exact",
      char_start: 40,
      char_end: 96,
      quote: "REQ-010 The refund window shall be thirty calendar days.",
    },
  ],
};

const OPEN_QUESTION: Requirement = {
  ...GROUNDED,
  id: "r2",
  ordinal: 2,
  external_ref: null,
  statement: "Reporting latency shall be TBD.",
  original_statement: "Reporting latency shall be TBD.",
  status: "unresolved",
  unresolved_reason: "The document says TBD rather than a value.",
  acceptance_criteria: [],
  evidence: [],
};

const LISTING = {
  items: [GROUNDED, OPEN_QUESTION],
  total: 2,
  counts: { proposed: 1, unresolved: 1 },
};

const ANALYSIS: AnalysisRun = {
  id: "a1",
  project_id: "p1",
  requirement_run_id: "run1",
  status: "succeeded",
  used_gap_agent: true,
  used_risk_agent: true,
  model_id: "stub:test",
  prompt_versions: { gap_analysis: "gap_analysis.v1" },
  requirement_count: 2,
  finding_count: 1,
  question_count: 1,
  unanchored_count: 3,
  error_message: null,
  started_at: "2026-01-01T00:01:00Z",
  finished_at: "2026-01-01T00:01:30Z",
  created_at: "2026-01-01T00:01:00Z",
};

const CONFLICT: Finding = {
  id: "f1",
  run_id: "a1",
  ordinal: 0,
  kind: "conflict",
  severity: "high",
  title: "Refund destination and partial refunds are in tension",
  detail: "One fixes the destination; the other permits any amount.",
  recommendation: "Decide what happens when the original method is closed.",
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
    { requirement_id: "r3", external_ref: "REQ-011" },
  ],
};

const QUESTION: ClarificationQuestion = {
  id: "q1",
  run_id: "a1",
  ordinal: 0,
  question: "Which currencies must refunds be issued in?",
  why_it_matters: "Rounding and fees differ per currency.",
  requirement_id: "r1",
  status: "open",
  answer: null,
  answered_at: null,
  promoted_requirement_id: null,
};

describe("RequirementsComponent", () => {
  let httpMock: HttpTestingController;
  let fixture: ComponentFixture<RequirementsComponent>;
  let auth: FakeAuthService;

  beforeEach(() => {
    auth = new FakeAuthService();
    TestBed.configureTestingModule({
      imports: [RequirementsComponent],
      providers: [
        provideZonelessChangeDetection(),
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: AuthService, useValue: auth },
      ],
    });
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => httpMock.verify({ ignoreCancelled: true }));

  /**
   * Mounts the page and selects the one project, flushing every call.
   *
   * `analysis` defaults to "no analysis has run", which is the state most
   * of these tests care nothing about. Pass a run to exercise the analysis
   * section; the findings and questions calls are then flushed too.
   */
  async function render(
    listing: object = LISTING,
    run: ExtractionRun | null = RUN,
    analysis: {
      run: AnalysisRun;
      findings?: readonly Finding[];
      questions?: readonly ClarificationQuestion[];
    } | null = null,
  ): Promise<HTMLElement> {
    fixture = TestBed.createComponent(RequirementsComponent);
    await fixture.whenStable();

    httpMock
      .expectOne((r) => r.url === "/api/v1/projects")
      .flush({ items: [{ id: "p1", name: "Payments" }], total: 1 });
    await tick();
    await fixture.whenStable();

    const component = fixture.componentInstance as unknown as {
      selectProject(id: string): Promise<void>;
    };
    const selected = component.selectProject("p1");
    await tick();

    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/documents")
      .flush({
        items: [{ id: "d1", filename: "srs_payments.pdf" }],
        total: 1,
      });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/requirements")
      .flush(listing);
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/requirements/runs")
      .flush({ items: run ? [run] : [] });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/analysis/runs")
      .flush({ items: analysis ? [analysis.run] : [] });
    await tick();

    if (analysis) {
      const findings = analysis.findings ?? [];
      const questions = analysis.questions ?? [];
      httpMock
        .expectOne((r) => r.url === `/api/v1/analysis/runs/${analysis.run.id}/findings`)
        .flush({
          items: findings,
          total: findings.length,
          counts_by_kind: {},
          counts_by_status: {},
        });
      httpMock
        .expectOne(
          (r) => r.url === `/api/v1/analysis/runs/${analysis.run.id}/questions`,
        )
        .flush({ items: questions, total: questions.length, counts: {} });
      await tick();
    }

    await selected;
    await fixture.whenStable();
    return fixture.nativeElement as HTMLElement;
  }

  it("shows the requirement with its document, page and verbatim quote", async () => {
    /**
     * The provenance is the product. A requirement rendered without the
     * sentence it came from is indistinguishable from one the system made
     * up, which is the single failure this phase exists to prevent.
     */
    const el = await render();
    const text = el.textContent ?? "";

    expect(text).toContain("REQ-010");
    expect(text).toContain("srs_payments.pdf");
    expect(text).toContain("p. 2");
    expect(text).toContain(
      "REQ-010 The refund window shall be thirty calendar days.",
    );
  });

  it("marks an unresolved entry differently and says why", async () => {
    const el = await render();
    const open = el.querySelector(".requirement.unresolved");

    expect(open).toBeTruthy();
    expect(open?.textContent).toContain(
      "The document says TBD rather than a value.",
    );
  });

  it("never offers approval on an unresolved entry", async () => {
    auth.grant(REQUIREMENT_REVIEW);

    const el = await render();
    const cards = Array.from(el.querySelectorAll(".requirement"));
    const open = cards.find((card) => card.classList.contains("unresolved"));
    const approve = Array.from(open?.querySelectorAll("button") ?? []).map(
      (b) => b.textContent?.trim(),
    );

    expect(approve).not.toContain("Approve");
    expect(open?.textContent).toContain("cannot be approved");
  });

  it("hides every review control from a reader without the permission", async () => {
    const el = await render();
    const labels = Array.from(el.querySelectorAll("button")).map((b) =>
      b.textContent?.trim(),
    );

    expect(labels).not.toContain("Approve");
    expect(labels).not.toContain("Reject");
    expect(labels).not.toContain("Edit");
  });

  it("hides the extract button from a reader who may not spend model calls", async () => {
    const el = await render();

    expect(el.textContent).not.toContain("Extract requirements");
  });

  it("offers extraction to a user who holds the permission", async () => {
    auth.grant(REQUIREMENT_EXTRACT);

    const el = await render();

    expect(el.textContent).toContain("Extract requirements");
  });

  it("reports that rules alone produced the list", async () => {
    const el = await render();

    expect(el.textContent).toContain("rules only");
    expect(el.textContent).toContain("could not be found in the documents");
  });

  it("filters by status and reloads from the server", async () => {
    const el = await render();
    const approved = Array.from(el.querySelectorAll(".filters button")).find(
      (b) => b.textContent?.includes("Approved"),
    ) as HTMLButtonElement;

    approved.click();
    await tick();

    const request = httpMock.expectOne(
      (r) =>
        r.url === "/api/v1/projects/p1/requirements" &&
        r.params.get("status") === "approved",
    );
    request.flush({ items: [], total: 0, counts: {} });
    await tick();
    await fixture.whenStable();

    expect(el.textContent).toContain("No requirements yet");
  });

  it("approves through the API and reloads the list", async () => {
    auth.grant(REQUIREMENT_REVIEW);
    const el = await render();

    const approve = Array.from(el.querySelectorAll(".actions button")).find(
      (b) => b.textContent?.trim() === "Approve",
    ) as HTMLButtonElement;
    approve.click();
    await tick();

    httpMock
      .expectOne("/api/v1/requirements/r1/approve")
      .flush({ ...GROUNDED, status: "approved" });
    await tick();
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/requirements")
      .flush({
        items: [{ ...GROUNDED, status: "approved" }, OPEN_QUESTION],
        total: 2,
        counts: { approved: 1, unresolved: 1 },
      });
    await tick();
    await fixture.whenStable();

    expect(el.querySelector(".requirement.approved")).toBeTruthy();
  });

  it("shows what the document said while an edit is open", async () => {
    /**
     * A reviewer rewording a requirement must be able to see the extracted
     * text at the same time, or the edit silently becomes the only record.
     */
    auth.grant(REQUIREMENT_REVIEW);
    const el = await render();

    const edit = Array.from(el.querySelectorAll(".actions button")).find(
      (b) => b.textContent?.trim() === "Edit",
    ) as HTMLButtonElement;
    edit.click();
    await fixture.whenStable();

    const editor = el.querySelector(".editor");
    expect(editor).toBeTruthy();
    expect(editor?.textContent).toContain("As extracted:");
    expect(editor?.textContent).toContain(
      "The refund window shall be thirty calendar days.",
    );
  });

  it("refuses to save an empty statement without calling the API", async () => {
    auth.grant(REQUIREMENT_REVIEW);
    const el = await render();

    const component = fixture.componentInstance as unknown as {
      beginEdit(r: Requirement): void;
      draftStatement: { set(value: string): void };
      saveEdit(r: Requirement): Promise<void>;
    };
    component.beginEdit(GROUNDED);
    component.draftStatement.set("   ");
    await component.saveEdit(GROUNDED);
    await fixture.whenStable();

    httpMock.verify();
    expect(el.textContent).toContain("cannot be empty");
  });

  it("says so when the run never reached the queue", async () => {
    /**
     * `queued: false` is the one outcome a spinner would misrepresent: the
     * run exists, nothing is working on it, and polling would never end.
     */
    auth.grant(REQUIREMENT_EXTRACT);
    const el = await render();

    const start = Array.from(el.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Extract requirements",
    ) as HTMLButtonElement;
    start.click();
    await tick();

    httpMock
      .expectOne("/api/v1/projects/p1/requirements/runs")
      .flush({ run: { ...RUN, status: "queued" }, queued: false });
    await tick();
    await fixture.whenStable();

    expect(el.textContent).toContain("did not reach the job queue");
  });

  it("surfaces the objectives the agent read from the prose", async () => {
    const el = await render();

    expect(el.querySelector(".profile")?.textContent).toContain(
      "Reduce refund disputes.",
    );
  });

  it("reports a failed load rather than rendering an empty page", async () => {
    fixture = TestBed.createComponent(RequirementsComponent);
    await fixture.whenStable();
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects")
      .flush({ detail: "nope" }, { status: 500, statusText: "Server Error" });
    await tick();
    await fixture.whenStable();

    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('[role="alert"]')).toBeTruthy();
  });

  // ------------------------------------------------------------ analysis

  it("renders a finding against the requirements it is anchored to", async () => {
    /**
     * The anchor is the product here, exactly as the quote is for a
     * requirement. A finding rendered without the requirements it is about
     * is indistinguishable from one the model invented.
     */
    const el = await render(LISTING, RUN, {
      run: ANALYSIS,
      findings: [CONFLICT],
    });
    const finding = el.querySelector(".finding");

    expect(finding).toBeTruthy();
    expect(finding?.querySelector(".anchor")?.textContent).toContain(
      "REQ-010, REQ-011",
    );
    expect(finding?.textContent).toContain("Conflict");
    expect(finding?.textContent).toContain(
      "Refund destination and partial refunds are in tension",
    );
  });

  it("shows the verified quote on a finding that carries one", async () => {
    const el = await render(LISTING, RUN, {
      run: ANALYSIS,
      findings: [CONFLICT],
    });
    const quote = el.querySelector(".finding blockquote");

    expect(quote?.textContent).toContain(
      "REQ-010 The refund window shall be thirty calendar days.",
    );
    expect(el.querySelector(".finding .evidence .source")?.textContent).toContain(
      "p. 2",
    );
  });

  it("shows no quote on a gap, which has nothing to quote", async () => {
    const gap: Finding = {
      ...CONFLICT,
      id: "f2",
      kind: "gap",
      title: "Nothing says what happens when a refund fails",
      quote: null,
      document_id: null,
      page_start: null,
      page_end: null,
      pagination_fidelity: null,
      char_start: null,
      char_end: null,
      is_grounded: false,
      anchors: [{ requirement_id: "r1", external_ref: "REQ-010" }],
    };

    const el = await render(LISTING, RUN, { run: ANALYSIS, findings: [gap] });

    expect(el.querySelector(".finding blockquote")).toBeNull();
    expect(el.querySelector(".finding .anchor")?.textContent).toContain(
      "REQ-010",
    );
  });

  it("says how many findings were discarded as unanchored", async () => {
    /** A UI that hides the count hides the guard. */
    const el = await render(LISTING, RUN, {
      run: ANALYSIS,
      findings: [CONFLICT],
    });

    expect(el.textContent).toContain("3 findings discarded as unanchored");
  });

  it("marks a dismissed finding distinctly rather than hiding it", async () => {
    const dismissed: Finding = {
      ...CONFLICT,
      status: "dismissed",
      review_note: "Different flows.",
    };

    const el = await render(LISTING, RUN, {
      run: ANALYSIS,
      findings: [dismissed],
    });

    expect(el.querySelector(".finding.dismissed")).toBeTruthy();
    expect(el.querySelector(".finding")?.textContent).toContain(
      "Different flows.",
    );
  });

  it("offers no review controls on a finding without the permission", async () => {
    const el = await render(LISTING, RUN, {
      run: ANALYSIS,
      findings: [CONFLICT],
    });

    expect(el.querySelector(".finding .actions")).toBeNull();
  });

  it("offers accept and dismiss to a reviewer", async () => {
    auth.grant(REQUIREMENT_REVIEW);

    const el = await render(LISTING, RUN, {
      run: ANALYSIS,
      findings: [CONFLICT],
    });
    const labels = Array.from(
      el.querySelectorAll(".finding .actions button"),
    ).map((button) => button.textContent?.trim());

    expect(labels).toEqual(["Accept", "Dismiss"]);
  });

  it("hides the answer box from someone who cannot review", async () => {
    const el = await render(LISTING, RUN, {
      run: ANALYSIS,
      questions: [QUESTION],
    });

    expect(el.querySelector(".question")?.textContent).toContain(
      "Which currencies must refunds be issued in?",
    );
    expect(el.querySelector(".question .actions")).toBeNull();
  });

  it("offers to answer a question but not yet to promote it", async () => {
    /** Promotion is a second, deliberate act — never the same keystroke. */
    auth.grant(REQUIREMENT_REVIEW);

    const el = await render(LISTING, RUN, {
      run: ANALYSIS,
      questions: [QUESTION],
    });
    const labels = Array.from(
      el.querySelectorAll(".question .actions button"),
    ).map((button) => button.textContent?.trim());

    expect(labels).toContain("Answer");
    expect(labels).not.toContain("Make this a requirement");
  });

  it("offers promotion only once a question has been answered", async () => {
    auth.grant(REQUIREMENT_REVIEW);
    const answered: ClarificationQuestion = {
      ...QUESTION,
      status: "answered",
      answer: "GBP and EUR only.",
      answered_at: "2026-01-02T00:00:00Z",
    };

    const el = await render(LISTING, RUN, {
      run: ANALYSIS,
      questions: [answered],
    });
    const labels = Array.from(
      el.querySelectorAll(".question .actions button"),
    ).map((button) => button.textContent?.trim());

    expect(labels).toContain("Make this a requirement");
    expect(el.querySelector(".question .answer")?.textContent).toContain(
      "GBP and EUR only.",
    );
  });

  it("hides the analyse button from someone who may not start one", async () => {
    const el = await render(LISTING, RUN);

    expect(el.textContent).not.toContain("Analyse requirements");
    expect(el.textContent).toContain(
      "Someone with permission to analyse needs to run it.",
    );
  });

  it("offers an analysis run to someone who may start one", async () => {
    auth.grant(REQUIREMENT_ANALYSE);

    const el = await render(LISTING, RUN);

    expect(el.textContent).toContain("Analyse requirements");
  });

  it("says plainly when an analysis found nothing because nothing read it", async () => {
    /**
     * "0 findings" on a specification nothing has read reads as a clean
     * bill of health. The run says otherwise, and the page must show it.
     */
    const unread: AnalysisRun = {
      ...ANALYSIS,
      status: "failed",
      finding_count: 0,
      question_count: 0,
      unanchored_count: 0,
      model_id: "mock:deterministic-v1",
      error_message:
        "No reasoning model is configured, so nothing analysed these requirements.",
    };

    const el = await render(LISTING, RUN, { run: unread });

    expect(el.textContent).toContain("No reasoning model is configured");
    expect(el.querySelector(".run-strip.bad")).toBeTruthy();
  });

  // --------------------------------------------------- carried forward

  it("says an inherited approval was carried forward", async () => {
    /**
     * An approval nobody made this run, shown as though they did, is the
     * same class of problem as an ungrounded requirement.
     */
    const carried: Requirement = {
      ...GROUNDED,
      status: "approved",
      reviewed_at: "2025-12-12T00:00:00Z",
      carried_from_id: "r0",
    };

    const el = await render({ items: [carried], total: 1, counts: {} });
    const card = el.querySelector(".requirement");

    expect(card?.textContent).toContain("carried forward");
    expect(card?.textContent).toContain("Nobody reviewed it in this one.");
  });

  it("says a promoted requirement has no document behind it", async () => {
    const promoted: Requirement = {
      ...GROUNDED,
      id: "r9",
      external_ref: null,
      source_engine: "human",
      statement: "GBP and EUR only, for the first release.",
      original_statement: "GBP and EUR only, for the first release.",
      acceptance_criteria: [],
      evidence: [],
    };

    const el = await render({ items: [promoted], total: 1, counts: {} });
    const card = el.querySelector(".requirement");

    expect(card?.textContent).toContain("a person asserted it");
    expect(card?.textContent).toContain(
      "Asserted by a person — no document states this",
    );
  });

  it("still offers approval on a promoted requirement with no evidence", async () => {
    auth.grant(REQUIREMENT_REVIEW);
    const promoted: Requirement = {
      ...GROUNDED,
      id: "r9",
      source_engine: "human",
      evidence: [],
    };

    const el = await render({ items: [promoted], total: 1, counts: {} });
    const labels = Array.from(
      el.querySelectorAll(".requirement .actions button"),
    ).map((button) => button.textContent?.trim());

    expect(labels).toContain("Approve");
  });
});
