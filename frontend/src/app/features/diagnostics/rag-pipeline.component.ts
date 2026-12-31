import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  signal,
} from "@angular/core";
import { FormsModule } from "@angular/forms";
import { firstValueFrom } from "rxjs";

import { DiagnosticsApi } from "@core/api/diagnostics.api";
import { DocumentsApi } from "@core/api/documents.api";
import { ProjectsApi } from "@core/api/projects.api";
import {
  ChunkInspection,
  DocumentChunkInspection,
  PipelineSnapshot,
  ProbePass,
  RetrievalProbeResponse,
  armLabel,
  modelSettingIsIgnored,
  overlapRatio,
  passWasKept,
} from "@models/diagnostics.models";
import { DocumentSummary } from "@models/document.models";
import { ProjectSummary } from "@models/project.models";
import { problemMessage } from "@shared/utils/problem-detail";
import { DIAGNOSTICS_STYLES } from "./diagnostics.styles";

/**
 * How retrieval works here, and what it just did. Owner-only.
 *
 * Three things the product could not previously answer:
 *
 * - *How is a document split?* The configured rule, and the chunks it
 *   actually produced, with the overlap **measured** rather than quoted.
 * - *What is the pipeline configured to do?* Live values from the server,
 *   so this page cannot describe a system that has been reconfigured.
 * - *Why did it cite that?* A probe that runs the real pipeline and shows
 *   each arm's ranking and the fused arithmetic.
 *
 * The page is read-only by design. Nothing here edits configuration: a
 * screen that could both explain and change the pipeline would make every
 * explanation on it a moving target.
 */
@Component({
  selector: "df-rag-pipeline",
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule],
  template: `
    <div class="page-head">
      <div>
        <h1>RAG pipeline</h1>
        <p>How documents are indexed and how answers are retrieved.</p>
      </div>
      <div class="spacer"></div>
    </div>

    <p class="owner-note">
      Visible to organisation owners only. These values come from the running
      server, not from documentation — if the deployment is configured
      differently, this page says so.
    </p>

    @if (error(); as message) {
      <div class="state" role="alert">{{ message }}</div>
    }

    <!-- ---------------------------------------------------- configuration -->
    <section class="panel">
      <h2>The pipeline, as configured</h2>
      <p class="lead">
        A document travels this path once on upload, and a question travels
        the retrieval half of it every time it is asked.
      </p>

      @if (pipeline(); as config) {
        <div class="stage">
          <h3>1 · Extraction</h3>
          <p class="how">
            Text is read page by page, and each page's character span is
            remembered. A chunk that later crosses a page boundary can then
            cite both pages rather than guessing one.
          </p>
        </div>

        <div class="stage">
          <h3>2 · Chunking — {{ config.chunking.strategy }}</h3>
          <p class="how">
            Pages are concatenated once, then cut into overlapping windows.
            The cut looks backwards from the window edge for the first real
            boundary it can find — paragraph break, then line break, then
            sentence end, then a space — and only splits mid-word when a
            single run of text is longer than a whole chunk. A chunk that
            began halfway through a sentence would embed badly and read
            worse when someone opens the citation.
          </p>
          <dl class="settings">
            <div><dt>Window size</dt><dd>{{ config.chunking.size_chars }} chars</dd></div>
            <div><dt>Overlap (max)</dt><dd>{{ config.chunking.overlap_chars }} chars</dd></div>
            <div><dt>Minimum chunk</dt><dd>{{ config.chunking.min_chars }} chars</dd></div>
            <div>
              <dt>Break lookback</dt>
              <dd>{{ config.chunking.max_break_lookback }} × window</dd>
            </div>
            <div>
              <dt>Break preference</dt>
              <dd>{{ breakOrder(config) }}</dd>
            </div>
          </dl>
        </div>

        <div class="stage">
          <h3>3 · Embedding</h3>
          <p class="how">
            Each chunk becomes a vector, stored in Postgres with pgvector and
            indexed with HNSW under cosine distance. The model that produced
            a vector is recorded alongside it and checked at query time:
            searching a corpus built by one model with a query embedded by
            another gives distances that are arithmetically valid and
            completely meaningless.
          </p>
          @if (!config.embedding.semantic) {
            <p class="how">
              <span class="chip" data-tone="warn">not semantic</span>
              This backend is a deterministic stand-in: similarity in its
              space does not reflect meaning, so the vector arm cannot tell a
              synonym from a stranger.
            </p>
          }
          @if (settingIgnored(config)) {
            <p class="how">
              <span class="chip" data-tone="warn">setting ignored</span>
              <code>EMBEDDING_MODEL</code> is set to
              <code>{{ config.embedding.configured_model }}</code>, but this
              backend names its own model and ignores it. The vectors were
              produced by <code>{{ config.embedding.model }}</code>.
            </p>
          }
          <dl class="settings">
            <div><dt>Backend</dt><dd>{{ config.embedding.backend }}</dd></div>
            <div><dt>Model in use</dt><dd>{{ config.embedding.model }}</dd></div>
            <div><dt>Dimensions</dt><dd>{{ config.embedding.dimensions }}</dd></div>
            <div><dt>Batch size</dt><dd>{{ config.embedding.batch_size }}</dd></div>
            <div>
              <dt>Distance cut-off</dt>
              <dd>{{ config.embedding.max_distance }}</dd>
            </div>
          </dl>
        </div>

        <div class="stage">
          <h3>4 · Retrieval</h3>
          <p class="how">
            @if (config.retrieval.hybrid_enabled) {
              Three arms run in sequence and are combined by Reciprocal Rank
              Fusion — each arm contributes <code>1 / (k + rank)</code>,
              summed. Ranks are fused rather than scores because a keyword
              rank, a trigram similarity and a cosine distance are three
              different scales measuring three different things. No arm is
              best at everything: keyword is exact on identifiers and blind
              to a misspelling, trigram survives the misspelling and cannot
              tell <code>REQ-010</code> from <code>REQ-013</code>, and the
              vector arm handles both of those but misses exact tokens.
            } @else {
              Hybrid retrieval is switched off: only the vector arm runs, and
              no fusion happens.
            }
          </p>
          <dl class="settings">
            <div><dt>Arms</dt><dd>{{ armNames(config) }}</dd></div>
            <div><dt>Passages returned</dt><dd>{{ config.retrieval.top_k }}</dd></div>
            <div><dt>Fusion k</dt><dd>{{ config.retrieval.fusion_k }}</dd></div>
            <div>
              <dt>Candidate multiplier</dt>
              <dd>{{ config.retrieval.candidate_multiplier }}×</dd>
            </div>
            <div>
              <dt>Fuzzy floor</dt>
              <dd>{{ config.retrieval.fuzzy_min_similarity }}</dd>
            </div>
            <div>
              <dt>Max attempts</dt>
              <dd>{{ config.retrieval.max_attempts }}</dd>
            </div>
            <div>
              <dt>Distance cut-off</dt>
              <dd>{{ config.retrieval.max_distance ?? "model default" }}</dd>
            </div>
            <div>
              <dt>LLM rerank</dt>
              <dd>{{ config.retrieval.llm_rerank ? "on" : "off" }}</dd>
            </div>
          </dl>
        </div>

        <div class="stage">
          <h3>5 · Routing</h3>
          <p class="how">
            @if (config.retrieval.routing_enabled) {
              A question carrying an identifier-shaped token
              (<code>REQ-010</code>) or a quoted phrase is classed
              <strong>lexical</strong>, and the keyword arm is weighted
              <strong>{{ config.retrieval.lexical_arm_weight }}</strong>. The
              user wants exact wording, so the arm that matches wording
              exactly gets more say. Everything else is
              <strong>conceptual</strong> and passes no weights at all, so
              the ordinary path is unchanged. Classification is string shape
              only — no model is called.
            } @else {
              Routing is switched off: every arm counts equally, whatever the
              question looks like.
            }
          </p>
        </div>

        <div class="stage">
          <h3>6 · Answering and citation checks</h3>
          <p class="how">
            Retrieved passages are grounded into a prompt, and the answer is
            required to cite them. Every citation is then checked against the
            passage it points at: numbers are compared before words, because
            two sentences can share every term and differ only in the figure
            — and the figure is usually the whole answer. A check that cannot
            tell abstains rather than guessing, since a false "unsupported"
            on a correct answer costs more than a missing one.
          </p>
          <dl class="settings">
            <div>
              <dt>Citation checking</dt>
              <dd>{{ config.validation.enabled ? "on" : "off" }}</dd>
            </div>
            <div>
              <dt>Overlap threshold</dt>
              <dd>{{ config.validation.min_overlap }}</dd>
            </div>
            <div>
              <dt>Model-assisted check</dt>
              <dd>{{ config.validation.llm_validation ? "on" : "off" }}</dd>
            </div>
          </dl>
        </div>
      } @else if (!error()) {
        <p class="state" role="status">Loading configuration…</p>
      }
    </section>

    <!-- ----------------------------------------------------- chunk viewer -->
    <section class="panel">
      <h2>What the chunker produced</h2>
      <p class="lead">
        The actual chunks stored for one document. Overlap is measured from
        the stored text, not read off the setting — the splitter takes a real
        break point early where it can, so what a chunk carries is usually
        less than the configured maximum.
      </p>

      <div class="picker">
        <label>
          Project
          <select
            [ngModel]="projectId()"
            (ngModelChange)="selectProject($event)"
            name="project"
          >
            <option value="">Choose a project…</option>
            @for (project of projects(); track project.id) {
              <option [value]="project.id">{{ project.name }}</option>
            }
          </select>
        </label>

        @if (documents().length) {
          <label>
            Document
            <select
              [ngModel]="documentId()"
              (ngModelChange)="selectDocument($event)"
              name="document"
            >
              <option value="">Choose a document…</option>
              @for (doc of documents(); track doc.id) {
                <option [value]="doc.id">{{ doc.filename }}</option>
              }
            </select>
          </label>
        } @else if (projectId()) {
          <span class="state">No indexed documents in this project.</span>
        }
      </div>

      @if (loadingChunks()) {
        <p class="state" role="status">Loading chunks…</p>
      } @else if (chunks(); as inspection) {
        <p class="lead">
          <strong>{{ inspection.chunk_count }}</strong> chunks ·
          configured {{ inspection.configured_size_chars }} chars with up to
          {{ inspection.configured_overlap_chars }} overlapping ·
          page numbers are {{ inspection.pagination_fidelity }}
        </p>
        @for (chunk of inspection.chunks; track chunk.chunk_index) {
          <article class="chunk">
            <div class="meta">
              <span class="ordinal">#{{ chunk.chunk_index }}</span>
              <span class="chip">{{ pageLabel(chunk) }}</span>
              <span class="chip">{{ chunk.character_count }} chars</span>
              @if (chunk.chunk_index > 0) {
                <span
                  class="chip"
                  data-tone="muted"
                  [title]="overlapTitle(chunk, inspection)"
                >
                  {{ chunk.overlap_with_previous }} shared with #{{
                    chunk.chunk_index - 1
                  }}
                </span>
              }
              <span class="chip" data-tone="muted">
                {{ chunk.content_hash_prefix }}
              </span>
            </div>
            <p class="text">{{ chunk.text }}</p>
          </article>
        }
      }
    </section>

    <!-- ----------------------------------------------------------- probe -->
    <section class="panel">
      <h2>Why did it retrieve that?</h2>
      <p class="lead">
        Runs the real retrieval pipeline against the selected project and
        reports what each arm found, in its own order, before and after
        fusion.
      </p>
      <p class="cost-note">
        This runs a real embedding call against the configured provider. It
        does not generate an answer and records nothing — no conversation, no
        message, no usage.
      </p>

      <form class="probe-form" (ngSubmit)="runProbe()">
        <input
          type="text"
          name="question"
          placeholder="What does REQ-010 say?"
          [ngModel]="question()"
          (ngModelChange)="question.set($event)"
          [disabled]="!projectId() || probing()"
        />
        <button
          type="submit"
          class="df-btn"
          [disabled]="!projectId() || !question().trim() || probing()"
        >
          {{ probing() ? "Running…" : "Probe" }}
        </button>
      </form>

      @if (!projectId()) {
        <p class="state">Choose a project above to probe it.</p>
      }

      @if (probe(); as result) {
        <p class="lead">
          Classified <strong>{{ result.query_class ?? "not classified" }}</strong>
          · strategy <code>{{ result.strategy }}</code>
          · {{ result.attempts }}
          {{ result.attempts === 1 ? "attempt" : "attempts" }}
          · graded <strong>{{ result.grade }}</strong> — {{ result.grade_reason }}
        </p>

        @for (pass of result.passes; track pass.query; let i = $index) {
          <div class="pass" [attr.data-kept]="wasKept(result, pass)">
            <h3>
              Pass {{ i + 1 }}: “{{ pass.query }}”
              @if (!wasKept(result, pass)) {
                <span class="chip" data-tone="warn">discarded</span>
              }
              @for (arm of weightedArms(pass); track arm) {
                <span class="chip" data-tone="muted">{{ arm }}</span>
              }
            </h3>

            @for (arm of pass.arms; track arm.arm) {
              <div class="arm">
                <h4>
                  {{ armName(arm.arm) }}
                  @if (arm.abstained) {
                    <span class="chip" data-tone="muted">found nothing</span>
                  }
                </h4>
                @if (!arm.abstained) {
                  <table class="hits">
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>Chunk</th>
                        <th>Score</th>
                        <th>Passage</th>
                      </tr>
                    </thead>
                    <tbody>
                      @for (hit of arm.hits; track hit.rank) {
                        <tr>
                          <td class="num">{{ hit.rank }}</td>
                          <td class="num">
                            #{{ hit.chunk_index }} · {{ hit.document_filename }}
                          </td>
                          <td class="num">{{ hitScore(hit) }}</td>
                          <td class="snippet">{{ hit.snippet }}</td>
                        </tr>
                      }
                    </tbody>
                  </table>
                }
              </div>
            }

            @if (pass.fused.length) {
              <div class="arm">
                <h4>After fusion</h4>
                <table class="hits">
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>Chunk</th>
                      <th>Score</th>
                      <th>Found by</th>
                      <th>Passage</th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (hit of pass.fused; track hit.rank) {
                      <tr>
                        <td class="num">{{ hit.rank }}</td>
                        <td class="num">
                          #{{ hit.chunk_index }} · {{ hit.document_filename }}
                        </td>
                        <td class="num">{{ hit.fused_score.toFixed(5) }}</td>
                        <td class="num">{{ foundBy(hit.ranks) }}</td>
                        <td class="snippet">{{ hit.snippet }}</td>
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            } @else {
              <p class="state">
                No fusion ran — hybrid retrieval is switched off.
              </p>
            }
          </div>
        }
      }
    </section>
  `,
  styles: [DIAGNOSTICS_STYLES],
})
export class RagPipelineComponent {
  private readonly api = inject(DiagnosticsApi);
  private readonly projectsApi = inject(ProjectsApi);
  private readonly documentsApi = inject(DocumentsApi);

  protected readonly pipeline = signal<PipelineSnapshot | null>(null);
  protected readonly projects = signal<readonly ProjectSummary[]>([]);
  protected readonly documents = signal<readonly DocumentSummary[]>([]);
  protected readonly chunks = signal<DocumentChunkInspection | null>(null);
  protected readonly probe = signal<RetrievalProbeResponse | null>(null);

  protected readonly projectId = signal("");
  protected readonly documentId = signal("");
  protected readonly question = signal("");

  protected readonly loadingChunks = signal(false);
  protected readonly probing = signal(false);
  protected readonly error = signal<string | null>(null);

  protected readonly hasProject = computed(() => this.projectId() !== "");

  constructor() {
    void this.load();
  }

  private async load(): Promise<void> {
    try {
      const [config, listing] = await Promise.all([
        firstValueFrom(this.api.pipeline()),
        firstValueFrom(this.projectsApi.list({ limit: 100 })),
      ]);
      this.pipeline.set(config);
      this.projects.set(listing.items);
    } catch (caught) {
      this.error.set(problemMessage(caught, "Could not load the pipeline."));
    }
  }

  protected async selectProject(projectId: string): Promise<void> {
    this.projectId.set(projectId);
    this.documentId.set("");
    this.documents.set([]);
    this.chunks.set(null);
    this.probe.set(null);
    if (!projectId) {
      return;
    }
    try {
      const listing = await firstValueFrom(
        this.documentsApi.list(projectId, { limit: 100 }),
      );
      // Only indexed documents have chunks to show. Listing the rest would
      // offer a choice that can only produce an empty panel.
      this.documents.set(
        listing.items.filter((doc) => doc.indexing_status === "indexed"),
      );
    } catch (caught) {
      this.error.set(problemMessage(caught, "Could not load documents."));
    }
  }

  protected async selectDocument(documentId: string): Promise<void> {
    this.documentId.set(documentId);
    this.chunks.set(null);
    if (!documentId) {
      return;
    }
    this.loadingChunks.set(true);
    try {
      this.chunks.set(
        await firstValueFrom(this.api.documentChunks(documentId)),
      );
    } catch (caught) {
      this.error.set(problemMessage(caught, "Could not load chunks."));
    } finally {
      this.loadingChunks.set(false);
    }
  }

  protected async runProbe(): Promise<void> {
    const projectId = this.projectId();
    const question = this.question().trim();
    if (!projectId || !question) {
      return;
    }
    this.probing.set(true);
    this.error.set(null);
    try {
      this.probe.set(await firstValueFrom(this.api.probe(projectId, question)));
    } catch (caught) {
      this.error.set(problemMessage(caught, "The probe failed."));
    } finally {
      this.probing.set(false);
    }
  }

  // ------------------------------------------------------------- rendering

  protected armName(arm: string): string {
    return armLabel(arm);
  }

  protected settingIgnored(config: PipelineSnapshot): boolean {
    return modelSettingIsIgnored(config.embedding);
  }

  protected armNames(config: PipelineSnapshot): string {
    return config.retrieval.arms.map(armLabel).join(", ");
  }

  protected breakOrder(config: PipelineSnapshot): string {
    return config.chunking.break_candidates
      .map((candidate) => JSON.stringify(candidate))
      .join(" ");
  }

  protected pageLabel(chunk: ChunkInspection): string {
    return chunk.page_start === chunk.page_end
      ? `p. ${chunk.page_start}`
      : `pp. ${chunk.page_start}–${chunk.page_end}`;
  }

  protected overlapTitle(
    chunk: ChunkInspection,
    inspection: DocumentChunkInspection,
  ): string {
    const ratio = overlapRatio(chunk, inspection.configured_overlap_chars);
    return `${Math.round(ratio * 100)}% of the configured ${inspection.configured_overlap_chars}-character maximum`;
  }

  protected wasKept(
    result: RetrievalProbeResponse,
    pass: ProbePass,
  ): boolean {
    return passWasKept(result, pass);
  }

  protected weightedArms(pass: ProbePass): readonly string[] {
    return Object.entries(pass.weights).map(
      ([arm, weight]) => `${armLabel(arm)} ×${weight}`,
    );
  }

  protected hitScore(hit: {
    readonly distance: number | null;
    readonly score: number | null;
  }): string {
    if (hit.distance !== null) {
      return `d ${hit.distance.toFixed(4)}`;
    }
    if (hit.score !== null) {
      return hit.score.toFixed(4);
    }
    return "—";
  }

  protected foundBy(ranks: Readonly<Record<string, number>>): string {
    return Object.entries(ranks)
      .map(([arm, rank]) => `${armLabel(arm)} #${rank}`)
      .join(", ");
  }
}
