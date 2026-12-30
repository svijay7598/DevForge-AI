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

  /** Mounts the page and selects the one project, flushing every call. */
  async function render(
    listing: object = LISTING,
    run: ExtractionRun | null = RUN,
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
});
