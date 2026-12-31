import { DatePipe } from "@angular/common";
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  signal,
} from "@angular/core";
import { RouterLink } from "@angular/router";
import { firstValueFrom } from "rxjs";

import { RagApi } from "@core/api/rag.api";
import { AuthService } from "@core/services/auth.service";
import { NotificationService } from "@core/services/notification.service";
import {
  Citation,
  ConversationSummary,
  ProjectIndexStatus,
  RagMessage,
  pageLabel,
  pageQualifier,
  citationIsContradicted,
  retrievalSourceLabels,
  wasReformulated,
} from "@models/rag.models";
import { problemMessage } from "@shared/utils/problem-detail";
import { RAG_STYLES } from "./rag.styles";

/**
 * Ask questions about a project's documents.
 *
 * Three display rules are load-bearing rather than decorative:
 *
 * 1. A citation always shows its page *and* how much that page number can
 *    be trusted. An approximate page rendered as an exact one is the one
 *    failure this feature cannot recover from, because the reader has no
 *    way to detect it.
 * 2. "Not enough evidence" is shown as an answer, not an error. It is the
 *    correct response to many questions about a specification.
 * 3. When the backend is running the offline lexical embedder, the screen
 *    says so. Results from it are not what the real model would return.
 */
@Component({
  selector: "df-chat",
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, DatePipe],
  template: `
    <div class="page-head">
      <div>
        <h1>Ask the documents</h1>
        <p>
          Questions are answered only from this project's uploaded documents,
          and every claim is cited back to the page it came from.
        </p>
      </div>
      <div class="spacer"></div>
      <a class="df-btn-quiet" [routerLink]="['/projects', id(), 'documents']">
        Documents
      </a>
      <a class="df-btn-quiet" [routerLink]="['/projects', id()]">
        Back to project
      </a>
    </div>

    @if (indexStatus(); as status) {
      @if (status.chunk_count === 0) {
        <div class="index-note" data-tone="warn">
          Nothing in this project has been indexed yet.
          @if (status.pending_documents > 0) {
            {{ status.pending_documents }} document(s) are still processing —
            questions will work once they finish.
          } @else if (status.stalled_documents > 0) {
            {{ status.stalled_documents }} document(s) were uploaded but never
            indexed, and will not start on their own. Open
            <a [routerLink]="['/projects', id(), 'documents']">Documents</a>
            and re-index them.
          } @else {
            Upload a BRD, SRS or FRD to get started.
          }
        </div>
      } @else if (status.stalled_documents > 0) {
        <div class="index-note" data-tone="warn">
          {{ status.stalled_documents }} document(s) were uploaded but never
          indexed, so answers cannot cite them. Open
          <a [routerLink]="['/projects', id(), 'documents']">Documents</a>
          and re-index them.
        </div>
      } @else if (!status.semantic) {
        <div class="index-note" data-tone="info">
          This environment is running the offline embedding backend (<code>{{
            status.embedding_model
          }}</code
          >), which matches wording rather than meaning. Answers are real but
          retrieval is weaker than with the production model.
        </div>
      }
      @if (status.failed_documents > 0) {
        <div class="index-note" data-tone="warn">
          {{ status.failed_documents }} document(s) could not be indexed and
          will not appear in answers.
        </div>
      }
    }

    <div class="chat-layout">
      <div>
        @if (turns().length === 0) {
          <div class="df-empty">
            <p>No questions yet.</p>
            <p class="hint">
              Try “What is the refund policy?” or “Which requirements cover
              authentication?”
            </p>
          </div>
        }

        <div class="thread">
          @for (turn of turns(); track turn.id) {
            <div
              class="turn"
              [attr.data-role]="turn.role"
              [attr.data-status]="turn.status"
            >
              <div class="who">
                {{ turn.role === "user" ? "You" : "DevForge" }}
                <span>· {{ turn.created_at | date: "short" }}</span>
              </div>
              <div class="bubble">{{ turn.content }}</div>

              @if (turn.role === "assistant") {
                @if (wasReformulated(turn)) {
                  <p class="reformulated">
                    Searched for
                    <strong>{{ turn.retrieval_query }}</strong>
                    instead
                  </p>
                }
                @if (
                  turn.status === "insufficient_evidence" &&
                  turn.retrieval_grade_reason
                ) {
                  <p class="refusal-reason">
                    {{ turn.retrieval_grade_reason }}
                  </p>
                }
                <div class="answer-meta">
                  @if (turn.status === "insufficient_evidence") {
                    <span class="chip" data-tone="warn"
                      >Not enough evidence</span
                    >
                  }
                  @if (turn.status === "failed") {
                    <span class="chip" data-tone="warn">Generation failed</span>
                  }
                  @if (turn.citations.length && !isGrounded(turn)) {
                    <span class="chip" data-tone="warn">
                      Uncited — passages shown for checking only
                    </span>
                  }
                  @if (turn.model) {
                    <span class="chip">{{ turn.model }}</span>
                  }
                  @if (turn.latency_ms !== null) {
                    <span class="chip">{{ turn.latency_ms }} ms</span>
                  }
                </div>

                @if (turn.citations.length) {
                  <div class="citations">
                    <h4>Sources</h4>
                    @for (citation of turn.citations; track citation.ordinal) {
                      <div
                        class="citation"
                        [attr.data-fidelity]="citation.pagination_fidelity"
                      >
                        <div class="source">
                          <span class="ordinal">[{{ citation.ordinal }}]</span>
                          @if (citation.document_id) {
                            <a
                              [routerLink]="[
                                '/documents',
                                citation.document_id,
                              ]"
                            >
                              {{ citation.document_filename }}
                            </a>
                          } @else {
                            <span>{{ citation.document_filename }}</span>
                          }
                          <span class="page">{{ pageText(citation) }}</span>
                          @for (
                            source of sourceLabels(citation);
                            track source
                          ) {
                            <span class="chip" data-tone="muted">{{
                              source
                            }}</span>
                          }
                          @if (isContradicted(citation)) {
                            <span class="chip" data-tone="warn"
                              >not supported</span
                            >
                          }
                        </div>
                        @if (citation.support_detail) {
                          <p class="support-detail">
                            {{ citation.support_detail }}
                          </p>
                        }
                        <p class="snippet">{{ citation.snippet }}</p>
                      </div>
                    }
                  </div>
                }
              }
            </div>
          }
        </div>

        @if (error(); as message) {
          <div class="df-error">{{ message }}</div>
        }

        <div class="composer">
          <textarea
            placeholder="Ask a question about this project's documents…"
            [value]="draft()"
            [disabled]="!canAsk() || asking()"
            (input)="onDraft($event)"
            (keydown)="onKeydown($event)"
          ></textarea>
          <button
            type="button"
            class="df-btn"
            [disabled]="!canSubmit()"
            (click)="submit()"
          >
            {{ asking() ? "Thinking…" : "Ask" }}
          </button>
        </div>
        @if (!canAsk()) {
          <p class="hint">
            Your role can read conversations but not start one.
          </p>
        }
      </div>

      <aside class="history">
        <h3>Conversations</h3>
        @if (conversations().length === 0) {
          <p class="empty">Nothing yet.</p>
        } @else {
          <ul>
            @for (item of conversations(); track item.id) {
              <li>
                <button
                  type="button"
                  [attr.data-active]="item.id === conversationId()"
                  (click)="open(item)"
                >
                  {{ item.title }}
                </button>
              </li>
            }
          </ul>
        }
        @if (conversationId()) {
          <button type="button" class="df-btn-quiet" (click)="startNew()">
            New conversation
          </button>
        }
      </aside>
    </div>
  `,
  styles: [RAG_STYLES],
})
export class ChatComponent {
  private readonly api = inject(RagApi);
  private readonly auth = inject(AuthService);
  private readonly notifications = inject(NotificationService);

  /** Project id, bound from the route. */
  readonly id = input.required<string>();

  protected readonly turns = signal<readonly RagMessage[]>([]);
  protected readonly conversations = signal<readonly ConversationSummary[]>([]);
  protected readonly conversationId = signal<string | null>(null);
  protected readonly indexStatus = signal<ProjectIndexStatus | null>(null);
  protected readonly draft = signal("");
  protected readonly asking = signal(false);
  protected readonly error = signal<string | null>(null);

  protected readonly canAsk = computed(() => this.auth.can("rag:query"));
  protected readonly canSubmit = computed(
    () => this.canAsk() && !this.asking() && this.draft().trim().length > 0,
  );

  constructor() {
    // Route inputs bind after construction, so the project id is read here
    // rather than in the constructor body.
    effect(() => {
      const projectId = this.id();
      void this.loadStatus(projectId);
      void this.loadConversations(projectId);
    });
  }

  protected pageText(citation: Citation): string {
    return `${pageLabel(citation)}${pageQualifier(citation.pagination_fidelity)}`;
  }

  /**
   * Which arms found a passage, as readable labels.
   *
   * Shown per citation rather than per answer because the arms disagree:
   * one passage can be the top semantic match while another was found only
   * because it contains the exact identifier that was asked about.
   */
  protected sourceLabels(citation: Citation): readonly string[] {
    return retrievalSourceLabels(citation);
  }

  /**
   * Whether to warn that a passage does not back the claim citing it.
   *
   * Only an outright contradiction is marked. An unchecked citation looks
   * exactly like an ordinary one, because flagging "we could not tell"
   * would train the reader to ignore the flag that means something.
   */
  protected isContradicted(citation: Citation): boolean {
    return citationIsContradicted(citation);
  }

  /**
   * Whether the question searched for differs from the one typed.
   *
   * Surfaced rather than hidden. Silently answering a different question is
   * the behaviour that makes a retrieval system feel untrustworthy, even
   * when the different question was the better one.
   */
  protected wasReformulated(turn: RagMessage): boolean {
    return wasReformulated(turn);
  }

  /**
   * Did the answer reference its sources, or are the citations simply
   * everything that was retrieved?
   *
   * Recomputed from the text rather than trusted from a flag, so a
   * conversation reloaded from the server renders the same way as one
   * answered a moment ago.
   */
  protected isGrounded(turn: RagMessage): boolean {
    return /\[\d+\]/.test(turn.content);
  }

  protected onDraft(event: Event): void {
    this.draft.set((event.target as HTMLTextAreaElement).value);
  }

  /** Enter sends; Shift+Enter makes a new line. */
  protected onKeydown(event: KeyboardEvent): void {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (this.canSubmit()) {
        void this.submit();
      }
    }
  }

  protected startNew(): void {
    this.conversationId.set(null);
    this.turns.set([]);
    this.error.set(null);
  }

  protected async open(conversation: ConversationSummary): Promise<void> {
    this.error.set(null);
    try {
      const loaded = await firstValueFrom(
        this.api.getConversation(conversation.id),
      );
      this.conversationId.set(loaded.id);
      this.turns.set(loaded.messages);
    } catch (cause) {
      this.error.set(
        problemMessage(cause, "Could not load that conversation."),
      );
    }
  }

  protected async submit(): Promise<void> {
    const question = this.draft().trim();
    if (!question || this.asking()) {
      return;
    }

    this.asking.set(true);
    this.error.set(null);
    const existing = this.conversationId();

    try {
      const response = await firstValueFrom(
        this.api.ask(this.id(), {
          question,
          ...(existing ? { conversation_id: existing } : {}),
        }),
      );
      // Appended rather than refetched: the response already carries both
      // turns, and a refetch would make the answer appear in two steps.
      this.turns.update((current) => [
        ...current,
        response.question,
        response.answer,
      ]);
      this.draft.set("");

      if (!existing) {
        this.conversationId.set(response.conversation_id);
        void this.loadConversations(this.id());
      }
      if (response.status === "failed") {
        this.notifications.error(
          "The model provider could not be reached. The question was saved — try again.",
        );
      }
    } catch (cause) {
      this.error.set(problemMessage(cause, "The question could not be sent."));
    } finally {
      this.asking.set(false);
    }
  }

  private async loadStatus(projectId: string): Promise<void> {
    try {
      this.indexStatus.set(
        await firstValueFrom(this.api.indexStatus(projectId)),
      );
    } catch {
      // A missing status panel is a cosmetic loss; the composer still works
      // and the API will say plainly if there is nothing to search.
      this.indexStatus.set(null);
    }
  }

  private async loadConversations(projectId: string): Promise<void> {
    try {
      const response = await firstValueFrom(
        this.api.listConversations(projectId, { limit: 25 }),
      );
      this.conversations.set(response.items);
    } catch (cause) {
      this.error.set(
        problemMessage(cause, "Could not load earlier conversations."),
      );
    }
  }
}
