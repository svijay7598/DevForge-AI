/** Mirrors backend/app/schemas/rag.py. */

import { PaginationFidelity } from "@models/document.models";

export type MessageRole = "user" | "assistant";

/**
 * Three outcomes, not two.
 *
 * `insufficient_evidence` is a *correct* answer to many questions about a
 * specification, and the UI must not dress it up as a failure. `failed`
 * means the provider could not be reached and the question is worth asking
 * again; the two deserve different affordances.
 */
export type RagAnswerStatus = "answered" | "insufficient_evidence" | "failed";

export type IndexingStatus =
  "pending" | "chunking" | "embedding" | "indexed" | "failed";

export interface Citation {
  readonly ordinal: number;
  readonly document_id: string | null;
  readonly document_filename: string;
  readonly page_start: number;
  readonly page_end: number;
  /**
   * How much the page numbers can be trusted. Rendered, never hidden: a
   * page number shown with more confidence than it deserves is the failure
   * this whole phase was built to avoid. See docs/adr/0009.
   */
  readonly pagination_fidelity: PaginationFidelity;
  readonly snippet: string;
  readonly distance: number | null;
}

export interface RagMessage {
  readonly id: string;
  readonly role: MessageRole;
  readonly content: string;
  readonly status: RagAnswerStatus | null;
  readonly model: string | null;
  readonly embedding_model: string | null;
  readonly latency_ms: number | null;
  readonly prompt_tokens: number | null;
  readonly completion_tokens: number | null;
  readonly error_message: string | null;
  readonly created_at: string;
  readonly citations: readonly Citation[];
}

export interface ConversationSummary {
  readonly id: string;
  readonly project_id: string;
  readonly title: string;
  readonly created_by_id: string | null;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface Conversation extends ConversationSummary {
  readonly messages: readonly RagMessage[];
}

export interface ConversationListResponse {
  readonly items: readonly ConversationSummary[];
  readonly total: number;
  readonly limit: number;
  readonly offset: number;
}

export interface AskRequest {
  readonly question: string;
  readonly conversation_id?: string;
  readonly document_ids?: readonly string[];
  readonly top_k?: number;
}

export interface AskResponse {
  readonly conversation_id: string;
  readonly question: RagMessage;
  readonly answer: RagMessage;
  readonly status: RagAnswerStatus;
  /**
   * Whether the model cited specific passages, or whether the citations are
   * simply everything that was retrieved. An uncited answer has not been
   * tied to its evidence and is labelled as such.
   */
  readonly grounded: boolean;
  readonly retrieved: number;
}

export interface ProjectIndexStatus {
  readonly project_id: string;
  readonly chunk_count: number;
  readonly indexed_documents: number;
  /** Genuinely in flight — extraction is running and these will finish. */
  readonly pending_documents: number;
  /** Short of indexed with nothing working on them. Never finishes unaided. */
  readonly stalled_documents: number;
  readonly failed_documents: number;
  readonly embedding_model: string;
  /**
   * False for the offline lexical backend, which matches words rather than
   * meaning. Shown to the user, because it changes which questions can be
   * answered at all.
   */
  readonly semantic: boolean;
}

/** "p. 4" or "pp. 4-5". */
export function pageLabel(citation: Citation): string {
  return citation.page_start === citation.page_end
    ? `p. ${citation.page_start}`
    : `pp. ${citation.page_start}\u2013${citation.page_end}`;
}

/**
 * How a page reference should be qualified.
 *
 * Returns a suffix rather than a boolean so the caller cannot accidentally
 * render an approximate page number as an exact one.
 */
export function pageQualifier(fidelity: PaginationFidelity): string {
  switch (fidelity) {
    case "exact":
      return "";
    case "approximate":
      return " (approximate)";
    case "none":
      return " (no page numbering)";
  }
}

export function isAnswerable(status: ProjectIndexStatus | null): boolean {
  return (status?.chunk_count ?? 0) > 0;
}
