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

/**
 * Three verdicts, and the asymmetry between them is the design.
 *
 * A wrong `unsupported` on a correct answer costs more than a missing one,
 * because a reader who sees one false alarm stops believing the rest. The
 * backend therefore reaches for `unchecked` whenever it is unsure.
 */
export type CitationSupport = "supported" | "unsupported" | "unchecked";

/** How a question was matched. `null` when routing was switched off. */
export type QueryClass = "lexical" | "conceptual";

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
  /**
   * Null for a passage found by keyword or trigram match. A `ts_rank` is not
   * a cosine distance, and the backend deliberately sends nothing rather
   * than a number that would render as though it were one.
   */
  readonly distance: number | null;
  /** Comma-separated arms that found this passage: `vector`, `keyword`, `fuzzy`. */
  readonly retrieval_sources: string | null;
  /**
   * Whether the passage actually says what the sentence citing it says.
   *
   * `null` means nothing looked — every citation recorded before this
   * existed, and every answer that cited nothing. That is deliberately not
   * the same as `unchecked`, which means something looked and could not
   * tell, and the two are rendered differently.
   */
  readonly support: CitationSupport | null;
  readonly support_detail: string | null;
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
  /** The query retrieval actually ran, which is not always the one typed. */
  readonly retrieval_query: string | null;
  /** 1 ordinarily; 2 when a reformulated retry ran and won. */
  readonly retrieval_attempts: number;
  /** `vector`, `hybrid-rrf`, or `hybrid-rrf+llm`. */
  readonly retrieval_strategy: string | null;
  /** Why retrieval was graded as it was, phrased for a person to read. */
  readonly retrieval_grade_reason: string | null;
  /** `lexical` when the question asked for exact characters. */
  readonly query_class: QueryClass | null;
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

/**
 * The arms that found a passage, as labels a reader can act on.
 *
 * The backend's wire names are accurate but not self-explanatory: a user
 * reading "fuzzy" against a citation has no idea that it means their typo
 * was matched by letter similarity.
 */
export function retrievalSourceLabels(citation: Citation): readonly string[] {
  const names: Record<string, string> = {
    vector: "meaning",
    keyword: "keyword",
    fuzzy: "near-spelling",
  };
  return (citation.retrieval_sources ?? "")
    .split(",")
    .map((source) => source.trim())
    .filter((source) => source.length > 0)
    .map((source) => names[source] ?? source);
}

/**
 * Whether the question that was searched for differs from the one asked.
 *
 * Worth surfacing rather than hiding: a user who sees an unexpected answer
 * deserves to know the system searched for something other than what they
 * typed, and a user whose typo was repaired learns the corpus's own wording.
 */
export function wasReformulated(message: RagMessage): boolean {
  return message.retrieval_attempts > 1 && message.retrieval_query !== null;
}

/**
 * Whether a citation should carry a warning.
 *
 * Only an outright `unsupported` does. `unchecked` and `null` both mean
 * "nobody established this either way", and decorating them would train the
 * reader to ignore the badge that matters.
 */
export function citationIsContradicted(citation: Citation): boolean {
  return citation.support === "unsupported";
}
