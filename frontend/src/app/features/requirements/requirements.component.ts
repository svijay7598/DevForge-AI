import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  signal,
} from "@angular/core";
import { FormsModule } from "@angular/forms";
import { firstValueFrom } from "rxjs";

import { AnalysisApi } from "@core/api/analysis.api";
import { DocumentsApi } from "@core/api/documents.api";
import { ProjectsApi } from "@core/api/projects.api";
import { RequirementsApi } from "@core/api/requirements.api";
import { AuthService } from "@core/services/auth.service";
import { DocumentSummary } from "@models/document.models";
import {
  AnalysisRun,
  ClarificationQuestion,
  Finding,
  FindingList,
  QuestionList,
  REQUIREMENT_ANALYSE,
  analysisIsPending,
  analysisSummary,
  anchorLabel,
  findingKindLabel,
  findingPageLabel,
  severityLabel,
} from "@models/findings.models";
import { ProjectSummary } from "@models/project.models";
import {
  Evidence,
  ExtractionRun,
  REQUIREMENT_EXTRACT,
  REQUIREMENT_REVIEW,
  Requirement,
  RequirementKind,
  RequirementList,
  RequirementPriority,
  RequirementStatus,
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
} from "@models/requirements.models";
import { problemMessage } from "@shared/utils/problem-detail";
import { REQUIREMENTS_STYLES } from "./requirements.styles";

/** How often a pending run is re-checked. */
const POLL_MS = 1500;

/** Give up polling rather than spin forever against a stuck worker. */
const POLL_LIMIT = 200;

const STATUS_FILTERS: readonly { value: RequirementStatus | ""; label: string }[] = [
  { value: "", label: "All" },
  { value: "proposed", label: "To review" },
  { value: "approved", label: "Approved" },
  { value: "rejected", label: "Rejected" },
  { value: "unresolved", label: "Unresolved" },
];

const KINDS: readonly RequirementKind[] = [
  "functional",
  "non_functional",
  "business_rule",
  "constraint",
  "unknown",
];

const PRIORITIES: readonly RequirementPriority[] = [
  "must",
  "should",
  "could",
  "wont",
  "unknown",
];

/**
 * Requirements extracted from a project's documents, and the review of them.
 *
 * The screen is arranged around one distinction, because the whole feature
 * depends on a reader seeing it: a **requirement** is something the
 * documents state, and carries the page and the sentence it came from; an
 * **unresolved** entry is something the system noticed and could not
 * source. The second is styled unlike the first, says why it is unresolved,
 * and cannot be approved at all.
 *
 * Approval is the human checkpoint the platform turns on — later phases
 * generate architecture and code from approved requirements — so the
 * controls for it are only rendered for a user the server would accept.
 * That is a courtesy, not the enforcement: every call is re-authorised.
 */
@Component({
  selector: "df-requirements",
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule],
  template: `
    <div class="page-head">
      <div>
        <h1>Requirements</h1>
        <p>What the documents ask for, and what a person has agreed to.</p>
      </div>
      <div class="spacer"></div>
    </div>

    @if (error(); as message) {
      <div class="state" role="alert">{{ message }}</div>
    }

    <div class="picker">
      <label for="project">Project</label>
      <select
        id="project"
        [ngModel]="projectId()"
        (ngModelChange)="selectProject($event)"
      >
        <option value="">Choose a project…</option>
        @for (project of projects(); track project.id) {
          <option [value]="project.id">{{ project.name }}</option>
        }
      </select>

      @if (hasProject() && canExtract()) {
        <button
          class="primary"
          type="button"
          [disabled]="busy() || pending()"
          (click)="startRun()"
        >
          {{ pending() ? "Extraction running…" : "Extract requirements" }}
        </button>
      }
    </div>

    @if (!hasProject()) {
      <p class="state">Choose a project to see its requirements.</p>
    }

    @if (run(); as current) {
      <div
        class="run-strip"
        [class.warn]="current.status === 'partial'"
        [class.bad]="current.status === 'failed'"
      >
        <strong>{{ summaryOf(current) }}</strong>
        @if (current.error_message && current.status !== "failed") {
          <span class="detail">{{ current.error_message }}</span>
        }
        @if (!queued()) {
          <span class="detail">
            The run was recorded but did not reach the job queue. It will not
            start until an operator requeues it.
          </span>
        }
      </div>

      @if (objectives(current); as list) {
        @if (list.length) {
          <div class="profile">
            <div>
              <h3>Business objectives the agent read</h3>
              <ul>
                @for (item of list; track item) {
                  <li>{{ item }}</li>
                }
              </ul>
            </div>
          </div>
        }
      }
    }

    @if (hasProject()) {
      <div class="filters">
        @for (filter of statusFilters; track filter.value) {
          <button
            type="button"
            [class.active]="status() === filter.value"
            (click)="selectStatus(filter.value)"
          >
            {{ filter.label }}
            @if (countFor(filter.value); as total) {
              <span class="count">{{ total }}</span>
            }
          </button>
        }
      </div>
    }

    @if (hasProject() && !busy() && requirements().length === 0) {
      <p class="state">
        No requirements yet.
        @if (canExtract()) {
          Run an extraction to read this project's documents.
        } @else {
          Someone with permission to extract needs to run it.
        }
      </p>
    }

    @for (requirement of requirements(); track requirement.id) {
      <article
        class="requirement"
        [class.unresolved]="unresolved(requirement)"
        [class.approved]="requirement.status === 'approved'"
        [class.rejected]="requirement.status === 'rejected'"
      >
        <header>
          @if (requirement.external_ref) {
            <span class="ref">{{ requirement.external_ref }}</span>
          } @else {
            <span class="ref none">unnumbered</span>
          }
          <div class="chips">
            @if (!unresolved(requirement)) {
              <span class="chip kind">{{ kindOf(requirement) }}</span>
              <span class="chip">{{ requirement.priority }}</span>
            }
            <span class="chip">{{ sourceOf(requirement) }}</span>
            <span class="chip">{{ requirement.status }}</span>
            @if (edited(requirement)) {
              <span class="chip edited">edited</span>
            }
            @if (carried(requirement)) {
              <span class="chip carried">carried forward</span>
            }
          </div>
        </header>

        <p class="statement">{{ requirement.statement }}</p>

        @if (carried(requirement)) {
          <p class="original">
            This decision was inherited from the same sentence in an earlier
            run. Nobody reviewed it in this one.
          </p>
        }

        @if (humanSourced(requirement)) {
          <p class="original">
            Promoted from a clarification answer. No document states this —
            a person asserted it.
          </p>
        }

        @if (requirement.unresolved_reason) {
          <p class="unresolved-reason">
            <strong>Not stated as a requirement.</strong>
            {{ requirement.unresolved_reason }}
          </p>
        }

        @for (item of requirement.evidence; track item.char_start) {
          <div class="evidence">
            <div class="source">
              {{ filenameFor(item) }} · {{ pageOf(item) }} · characters
              {{ item.char_start }}–{{ item.char_end }}
            </div>
            <blockquote>{{ item.quote }}</blockquote>
          </div>
        } @empty {
          @if (!unresolved(requirement)) {
            <div class="evidence missing">
              No supporting passage was recorded for this requirement.
            </div>
          }
        }

        @if (requirement.acceptance_criteria.length) {
          <ul class="criteria">
            @for (criterion of requirement.acceptance_criteria; track criterion) {
              <li>{{ criterion }}</li>
            }
          </ul>
        }

        @if (canReview()) {
          @if (editing() === requirement.id) {
            <div class="editor">
              <textarea
                [ngModel]="draftStatement()"
                (ngModelChange)="draftStatement.set($event)"
                aria-label="Requirement statement"
              ></textarea>
              <p class="original">
                As extracted: {{ requirement.original_statement }}
              </p>
              <div class="row">
                <select
                  [ngModel]="draftKind()"
                  (ngModelChange)="draftKind.set($event)"
                  aria-label="Kind"
                >
                  @for (kind of kinds; track kind) {
                    <option [value]="kind">{{ labelForKind(kind) }}</option>
                  }
                </select>
                <select
                  [ngModel]="draftPriority()"
                  (ngModelChange)="draftPriority.set($event)"
                  aria-label="Priority"
                >
                  @for (priority of priorities; track priority) {
                    <option [value]="priority">{{ priority }}</option>
                  }
                </select>
                <button
                  class="primary"
                  type="button"
                  [disabled]="busy()"
                  (click)="saveEdit(requirement)"
                >
                  Save
                </button>
                <button type="button" (click)="cancelEdit()">Cancel</button>
              </div>
              @if (requirement.status === "approved") {
                <p class="original">
                  Saving returns this to “to review”: the approval was given
                  for different wording.
                </p>
              }
            </div>
          } @else {
            <div class="actions">
              @if (approvable(requirement)) {
                <button
                  type="button"
                  [disabled]="busy()"
                  (click)="approve(requirement)"
                >
                  Approve
                </button>
              } @else if (unresolved(requirement)) {
                <span class="note">
                  Unresolved entries cannot be approved — resolve it in the
                  document and extract again, or reject it.
                </span>
              }
              <button
                class="danger"
                type="button"
                [disabled]="busy()"
                (click)="reject(requirement)"
              >
                Reject
              </button>
              <button type="button" (click)="beginEdit(requirement)">
                Edit
              </button>
              @if (requirement.review_note) {
                <span class="note">“{{ requirement.review_note }}”</span>
              }
            </div>
          }
        }
      </article>
    }

    @if (hasProject() && run()) {
      <div class="section-head">
        <h2>Analysis</h2>
        <p>What this requirement set does not say.</p>
        <div class="spacer"></div>
        @if (canAnalyse()) {
          <button
            type="button"
            [disabled]="busy() || analysisPending()"
            (click)="startAnalysis()"
          >
            {{ analysisPending() ? "Analysing…" : "Analyse requirements" }}
          </button>
        }
      </div>

      @if (analysis(); as current) {
        <div
          class="run-strip"
          [class.warn]="current.status === 'partial'"
          [class.bad]="current.status === 'failed'"
        >
          <strong>{{ analysisSummaryOf(current) }}</strong>
          @if (current.error_message && current.status !== "failed") {
            <span class="detail">{{ current.error_message }}</span>
          }
          @if (!analysisQueued()) {
            <span class="detail">
              The analysis was recorded but did not reach the job queue. It
              will not start until an operator requeues it.
            </span>
          }
        </div>
      } @else {
        <p class="state">
          No analysis yet.
          @if (canAnalyse()) {
            Run one to see gaps, conflicts and risks in this set.
          } @else {
            Someone with permission to analyse needs to run it.
          }
        </p>
      }

      @for (item of findings(); track item.id) {
        <article
          class="finding"
          [class.accepted]="item.status === 'accepted'"
          [class.dismissed]="item.status === 'dismissed'"
        >
          <header>
            <span class="chip kind">{{ kindOfFinding(item) }}</span>
            <h3>{{ item.title }}</h3>
            <span class="chip severity-{{ item.severity }}">
              {{ severityOf(item) }}
            </span>
            <span class="chip">{{ item.status }}</span>
          </header>

          <p class="anchor">{{ anchorOf(item) }}</p>
          <p class="detail">{{ item.detail }}</p>

          @if (item.quote) {
            <div class="evidence">
              <div class="source">{{ pageOfFinding(item) }}</div>
              <blockquote>{{ item.quote }}</blockquote>
            </div>
          }

          @if (item.recommendation) {
            <p class="recommendation">
              <strong>Suggested:</strong> {{ item.recommendation }}
            </p>
          }

          @if (canReview() && item.status === "open") {
            <div class="actions">
              <button
                type="button"
                [disabled]="busy()"
                (click)="acceptFinding(item)"
              >
                Accept
              </button>
              <button
                class="danger"
                type="button"
                [disabled]="busy()"
                (click)="dismissFinding(item)"
              >
                Dismiss
              </button>
            </div>
          } @else if (item.review_note) {
            <div class="actions">
              <span class="note">“{{ item.review_note }}”</span>
            </div>
          }
        </article>
      }

      @if (questions().length) {
        <div class="section-head">
          <h2>Open questions</h2>
          <p>Answering records what you said. It does not create anything.</p>
        </div>
      }

      @for (item of questions(); track item.id) {
        <article
          class="question"
          [class.answered]="item.status === 'answered'"
          [class.promoted]="item.status === 'promoted'"
          [class.dismissed]="item.status === 'dismissed'"
        >
          <p class="ask">{{ item.question }}</p>
          @if (item.why_it_matters) {
            <p class="why">{{ item.why_it_matters }}</p>
          }
          @if (item.answer) {
            <p class="answer">{{ item.answer }}</p>
          }

          @if (canReview()) {
            @if (answering() === item.id) {
              <div class="editor">
                <textarea
                  [ngModel]="draftAnswer()"
                  (ngModelChange)="draftAnswer.set($event)"
                  aria-label="Answer"
                ></textarea>
                <div class="row">
                  <button
                    class="primary"
                    type="button"
                    [disabled]="busy()"
                    (click)="saveAnswer(item)"
                  >
                    Save answer
                  </button>
                  <button type="button" (click)="cancelAnswer()">Cancel</button>
                </div>
              </div>
            } @else {
              <div class="actions">
                @if (item.status !== "promoted") {
                  <button type="button" (click)="beginAnswer(item)">
                    {{ item.answer ? "Change answer" : "Answer" }}
                  </button>
                }
                @if (item.status === "answered") {
                  <button
                    class="primary"
                    type="button"
                    [disabled]="busy()"
                    (click)="promote(item)"
                  >
                    Make this a requirement
                  </button>
                }
                @if (item.status === "promoted") {
                  <span class="note">
                    Promoted to a requirement, marked as asserted by a person
                    and still waiting for approval.
                  </span>
                }
                @if (item.status === "open" || item.status === "answered") {
                  <button
                    class="danger"
                    type="button"
                    [disabled]="busy()"
                    (click)="dismissQuestion(item)"
                  >
                    Not worth answering
                  </button>
                }
              </div>
            }
          }
        </article>
      }
    }
  `,
  styles: [REQUIREMENTS_STYLES],
})
export class RequirementsComponent {
  private readonly api = inject(RequirementsApi);
  private readonly analysisApi = inject(AnalysisApi);
  private readonly projectsApi = inject(ProjectsApi);
  private readonly documentsApi = inject(DocumentsApi);
  private readonly auth = inject(AuthService);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly statusFilters = STATUS_FILTERS;
  protected readonly kinds = KINDS;
  protected readonly priorities = PRIORITIES;

  protected readonly projects = signal<readonly ProjectSummary[]>([]);
  protected readonly listing = signal<RequirementList | null>(null);
  protected readonly run = signal<ExtractionRun | null>(null);
  protected readonly queued = signal(true);

  protected readonly projectId = signal("");
  protected readonly status = signal<RequirementStatus | "">("");
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);

  protected readonly analysis = signal<AnalysisRun | null>(null);
  protected readonly analysisQueued = signal(true);
  protected readonly findings = signal<readonly Finding[]>([]);
  protected readonly questions = signal<readonly ClarificationQuestion[]>([]);
  protected readonly answering = signal<string | null>(null);
  protected readonly draftAnswer = signal("");

  protected readonly editing = signal<string | null>(null);
  protected readonly draftStatement = signal("");
  protected readonly draftKind = signal<RequirementKind>("unknown");
  protected readonly draftPriority = signal<RequirementPriority>("unknown");

  private readonly filenames = signal<ReadonlyMap<string, string>>(new Map());
  private polling = false;
  private pollingAnalysis = false;
  private disposed = false;

  protected readonly hasProject = computed(() => this.projectId() !== "");
  protected readonly requirements = computed(
    () => this.listing()?.items ?? [],
  );
  protected readonly pending = computed(() => {
    const current = this.run();
    return current !== null && runIsPending(current);
  });

  protected readonly canExtract = computed(() =>
    this.auth.can(REQUIREMENT_EXTRACT),
  );
  protected readonly canReview = computed(() =>
    this.auth.can(REQUIREMENT_REVIEW),
  );
  protected readonly canAnalyse = computed(() =>
    this.auth.can(REQUIREMENT_ANALYSE),
  );
  protected readonly analysisPending = computed(() => {
    const current = this.analysis();
    return current !== null && analysisIsPending(current);
  });

  constructor() {
    this.destroyRef.onDestroy(() => {
      this.disposed = true;
    });
    void this.loadProjects();
  }

  // --------------------------------------------------------------- loading

  private async loadProjects(): Promise<void> {
    try {
      const listing = await firstValueFrom(this.projectsApi.list({ limit: 100 }));
      this.projects.set(listing.items);
    } catch (caught) {
      this.error.set(problemMessage(caught, "Could not load projects."));
    }
  }

  protected async selectProject(projectId: string): Promise<void> {
    this.projectId.set(projectId);
    this.listing.set(null);
    this.run.set(null);
    this.queued.set(true);
    this.clearAnalysis();
    this.cancelEdit();
    if (!projectId) {
      return;
    }
    await Promise.all([
      this.loadFilenames(projectId),
      this.loadRequirements(),
      this.loadLatestRun(projectId),
      this.loadLatestAnalysis(projectId),
    ]);
  }

  protected async selectStatus(status: RequirementStatus | ""): Promise<void> {
    this.status.set(status);
    this.cancelEdit();
    await this.loadRequirements();
  }

  private async loadRequirements(): Promise<void> {
    const projectId = this.projectId();
    if (!projectId) {
      return;
    }
    this.busy.set(true);
    try {
      const status = this.status();
      this.listing.set(
        await firstValueFrom(
          this.api.list(projectId, status ? { status } : {}),
        ),
      );
    } catch (caught) {
      this.error.set(problemMessage(caught, "Could not load requirements."));
    } finally {
      this.busy.set(false);
    }
  }

  /**
   * Document names, so evidence can say which file it came from.
   *
   * Evidence carries a document id because that is what the database
   * stores; a citation reading "document 4f50738…" would be provenance
   * nobody can act on.
   */
  private async loadFilenames(projectId: string): Promise<void> {
    try {
      const listing = await firstValueFrom(
        this.documentsApi.list(projectId, { limit: 100 }),
      );
      this.filenames.set(
        new Map(
          listing.items.map((doc: DocumentSummary) => [doc.id, doc.filename]),
        ),
      );
    } catch {
      // A missing name degrades the citation; it does not break the page,
      // and the page is more useful than the error would be.
      this.filenames.set(new Map());
    }
  }

  private async loadLatestRun(projectId: string): Promise<void> {
    try {
      const runs = await firstValueFrom(this.api.runs(projectId));
      const latest = runs.items[0] ?? null;
      this.run.set(latest);
      if (latest && runIsPending(latest)) {
        void this.poll(latest.id);
      }
    } catch (caught) {
      this.error.set(problemMessage(caught, "Could not load extraction runs."));
    }
  }

  // ------------------------------------------------------------------ runs

  protected async startRun(): Promise<void> {
    const projectId = this.projectId();
    if (!projectId) {
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    try {
      const started = await firstValueFrom(this.api.startRun(projectId));
      this.run.set(started.run);
      this.queued.set(started.queued);
      if (started.queued) {
        void this.poll(started.run.id);
      }
    } catch (caught) {
      this.error.set(problemMessage(caught, "Could not start the run."));
    } finally {
      this.busy.set(false);
    }
  }

  /**
   * Watch a run until it settles.
   *
   * Bounded, and stopped on destroy. An unbounded poll against a worker
   * that died would be a tab quietly making a request every second and a
   * half for as long as it stays open.
   */
  private async poll(runId: string): Promise<void> {
    if (this.polling) {
      return;
    }
    this.polling = true;
    try {
      for (let attempt = 0; attempt < POLL_LIMIT; attempt += 1) {
        await new Promise((resolve) => setTimeout(resolve, POLL_MS));
        if (this.disposed) {
          return;
        }
        let current: ExtractionRun;
        try {
          current = await firstValueFrom(this.api.run(runId));
        } catch {
          return;
        }
        this.run.set(current);
        if (!runIsPending(current)) {
          await this.loadRequirements();
          return;
        }
      }
    } finally {
      this.polling = false;
    }
  }

  // -------------------------------------------------------------- analysis

  private clearAnalysis(): void {
    this.analysis.set(null);
    this.analysisQueued.set(true);
    this.findings.set([]);
    this.questions.set([]);
    this.cancelAnswer();
  }

  private async loadLatestAnalysis(projectId: string): Promise<void> {
    try {
      const runs = await firstValueFrom(this.analysisApi.runs(projectId));
      const latest = runs.items[0] ?? null;
      this.analysis.set(latest);
      if (!latest) {
        return;
      }
      if (analysisIsPending(latest)) {
        void this.pollAnalysis(latest.id);
      } else {
        await this.loadAnalysisContents(latest.id);
      }
    } catch (caught) {
      this.error.set(problemMessage(caught, "Could not load analysis runs."));
    }
  }

  private async loadAnalysisContents(runId: string): Promise<void> {
    try {
      const [findings, questions]: [FindingList, QuestionList] =
        await Promise.all([
          firstValueFrom(this.analysisApi.findings(runId)),
          firstValueFrom(this.analysisApi.questions(runId)),
        ]);
      this.findings.set(findings.items);
      this.questions.set(questions.items);
    } catch (caught) {
      this.error.set(problemMessage(caught, "Could not load the findings."));
    }
  }

  protected async startAnalysis(): Promise<void> {
    const projectId = this.projectId();
    if (!projectId) {
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    try {
      const started = await firstValueFrom(
        this.analysisApi.startRun(projectId),
      );
      this.analysis.set(started.run);
      this.analysisQueued.set(started.queued);
      this.findings.set([]);
      this.questions.set([]);
      if (started.queued) {
        void this.pollAnalysis(started.run.id);
      }
    } catch (caught) {
      this.error.set(problemMessage(caught, "Could not start the analysis."));
    } finally {
      this.busy.set(false);
    }
  }

  /** Watch an analysis until it settles. Bounded, and stopped on destroy. */
  private async pollAnalysis(runId: string): Promise<void> {
    if (this.pollingAnalysis) {
      return;
    }
    this.pollingAnalysis = true;
    try {
      for (let attempt = 0; attempt < POLL_LIMIT; attempt += 1) {
        await new Promise((resolve) => setTimeout(resolve, POLL_MS));
        if (this.disposed) {
          return;
        }
        let current: AnalysisRun;
        try {
          current = await firstValueFrom(this.analysisApi.run(runId));
        } catch {
          return;
        }
        this.analysis.set(current);
        if (!analysisIsPending(current)) {
          await this.loadAnalysisContents(current.id);
          return;
        }
      }
    } finally {
      this.pollingAnalysis = false;
    }
  }

  protected async acceptFinding(item: Finding): Promise<void> {
    await this.actOnAnalysis(() =>
      firstValueFrom(this.analysisApi.accept(item.id)),
    );
  }

  protected async dismissFinding(item: Finding): Promise<void> {
    await this.actOnAnalysis(() =>
      firstValueFrom(this.analysisApi.dismiss(item.id)),
    );
  }

  protected beginAnswer(item: ClarificationQuestion): void {
    this.answering.set(item.id);
    this.draftAnswer.set(item.answer ?? "");
  }

  protected cancelAnswer(): void {
    this.answering.set(null);
    this.draftAnswer.set("");
  }

  protected async saveAnswer(item: ClarificationQuestion): Promise<void> {
    const answer = this.draftAnswer().trim();
    if (!answer) {
      this.error.set("An answer cannot be empty.");
      return;
    }
    await this.actOnAnalysis(() =>
      firstValueFrom(this.analysisApi.answer(item.id, answer)),
    );
    this.cancelAnswer();
  }

  protected async dismissQuestion(item: ClarificationQuestion): Promise<void> {
    await this.actOnAnalysis(() =>
      firstValueFrom(this.analysisApi.dismissQuestion(item.id)),
    );
  }

  /**
   * Turn an answer into a requirement.
   *
   * Reloads the requirement list as well as the questions: the new
   * requirement appears there, `proposed` and marked as asserted by a
   * person, and a screen that showed the question as promoted without
   * showing what it produced would be telling half the story.
   */
  protected async promote(item: ClarificationQuestion): Promise<void> {
    this.busy.set(true);
    this.error.set(null);
    try {
      await firstValueFrom(this.analysisApi.promote(item.id));
      const current = this.analysis();
      await Promise.all([
        this.loadRequirements(),
        current ? this.loadAnalysisContents(current.id) : Promise.resolve(),
      ]);
    } catch (caught) {
      this.error.set(problemMessage(caught, "The change was not saved."));
    } finally {
      this.busy.set(false);
    }
  }

  private async actOnAnalysis(operation: () => Promise<unknown>): Promise<void> {
    this.busy.set(true);
    this.error.set(null);
    try {
      await operation();
      const current = this.analysis();
      if (current) {
        // Reloaded rather than patched in place, for the reason the
        // requirement list is: the counts move too.
        await this.loadAnalysisContents(current.id);
      }
    } catch (caught) {
      this.error.set(problemMessage(caught, "The change was not saved."));
    } finally {
      this.busy.set(false);
    }
  }

  // ---------------------------------------------------------------- review

  protected async approve(requirement: Requirement): Promise<void> {
    await this.act(() => firstValueFrom(this.api.approve(requirement.id)));
  }

  protected async reject(requirement: Requirement): Promise<void> {
    await this.act(() => firstValueFrom(this.api.reject(requirement.id)));
  }

  protected beginEdit(requirement: Requirement): void {
    this.editing.set(requirement.id);
    this.draftStatement.set(requirement.statement);
    this.draftKind.set(requirement.kind);
    this.draftPriority.set(requirement.priority);
  }

  protected cancelEdit(): void {
    this.editing.set(null);
    this.draftStatement.set("");
  }

  protected async saveEdit(requirement: Requirement): Promise<void> {
    const statement = this.draftStatement().trim();
    if (!statement) {
      this.error.set("A requirement statement cannot be empty.");
      return;
    }
    await this.act(() =>
      firstValueFrom(
        this.api.edit(requirement.id, {
          statement,
          kind: this.draftKind(),
          priority: this.draftPriority(),
        }),
      ),
    );
    this.cancelEdit();
  }

  private async act(operation: () => Promise<Requirement>): Promise<void> {
    this.busy.set(true);
    this.error.set(null);
    try {
      await operation();
      // Reloaded rather than patched in place: the filtered list and the
      // per-status counts both move, and a screen that disagrees with the
      // server about what is approved is worse than one that blinks.
      await this.loadRequirements();
    } catch (caught) {
      this.error.set(problemMessage(caught, "The change was not saved."));
    } finally {
      this.busy.set(false);
    }
  }

  // ------------------------------------------------------------- rendering

  protected countFor(status: RequirementStatus | ""): number | null {
    const counts = this.listing()?.counts ?? {};
    if (status === "") {
      const total = Object.values(counts).reduce((sum, item) => sum + item, 0);
      return total || null;
    }
    return counts[status] ?? null;
  }

  protected summaryOf(run: ExtractionRun): string {
    return runSummary(run);
  }

  protected objectives(run: ExtractionRun): readonly string[] {
    const value = run.brd_profile["objectives"];
    return Array.isArray(value) ? (value as string[]) : [];
  }

  protected unresolved(requirement: Requirement): boolean {
    return isUnresolved(requirement);
  }

  protected approvable(requirement: Requirement): boolean {
    return canApprove(requirement);
  }

  protected edited(requirement: Requirement): boolean {
    return wasEdited(requirement);
  }

  protected kindOf(requirement: Requirement): string {
    return kindLabel(requirement.kind);
  }

  protected labelForKind(kind: RequirementKind): string {
    return kindLabel(kind);
  }

  protected sourceOf(requirement: Requirement): string {
    return sourceLabel(requirement.source_engine);
  }

  protected pageOf(evidence: Evidence): string {
    return pageLabel(evidence);
  }

  protected filenameFor(evidence: Evidence): string {
    return this.filenames().get(evidence.document_id) ?? "this project";
  }

  protected carried(requirement: Requirement): boolean {
    return wasCarriedForward(requirement);
  }

  protected humanSourced(requirement: Requirement): boolean {
    return isHumanSourced(requirement);
  }

  protected analysisSummaryOf(run: AnalysisRun): string {
    return analysisSummary(run);
  }

  protected kindOfFinding(item: Finding): string {
    return findingKindLabel(item.kind);
  }

  protected severityOf(item: Finding): string {
    return severityLabel(item.severity);
  }

  protected anchorOf(item: Finding): string {
    return anchorLabel(item);
  }

  protected pageOfFinding(item: Finding): string {
    return findingPageLabel(item) ?? "in this project's documents";
  }
}
