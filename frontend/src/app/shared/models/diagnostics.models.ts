/**
 * Mirrors backend/app/schemas/diagnostics.py.
 *
 * Hand-written like the rest of the models for now; Phase 10 replaces these
 * with types generated from the OpenAPI document so they cannot drift.
 */

/** The permission that gates every endpoint in this file. Owner-only. */
export const RAG_INSPECT = "rag:inspect";

export interface ChunkingSnapshot {
  readonly size_chars: number;
  readonly overlap_chars: number;
  readonly min_chars: number;
  readonly break_candidates: readonly string[];
  readonly max_break_lookback: number;
  readonly strategy: string;
}

export interface EmbeddingSnapshot {
  readonly backend: string;
  /** What is really embedding, read from the live embedder. */
  readonly model: string;
  /**
   * The raw `EMBEDDING_MODEL` setting. Backends that name their own model
   * ignore it, so this can differ from `model` — and when it does, that is
   * worth showing rather than hiding.
   */
  readonly configured_model: string;
  readonly dimensions: number;
  readonly batch_size: number;
  /** False for the deterministic stand-in, whose space carries no meaning. */
  readonly semantic: boolean;
  readonly max_distance: number;
}

/** Is the configured model being ignored by the backend in use? */
export function modelSettingIsIgnored(embedding: EmbeddingSnapshot): boolean {
  return embedding.configured_model !== embedding.model;
}

export interface RetrievalSnapshot {
  readonly hybrid_enabled: boolean;
  readonly arms: readonly string[];
  readonly top_k: number;
  readonly candidate_multiplier: number;
  readonly fusion_k: number;
  readonly fuzzy_min_similarity: number;
  readonly vocabulary_min_similarity: number;
  readonly max_attempts: number;
  readonly routing_enabled: boolean;
  readonly lexical_arm_weight: number;
  readonly llm_rerank: boolean;
  readonly max_distance: number | null;
}

export interface ValidationSnapshot {
  readonly enabled: boolean;
  readonly llm_validation: boolean;
  readonly min_overlap: number;
}

export interface PipelineSnapshot {
  readonly chunking: ChunkingSnapshot;
  readonly embedding: EmbeddingSnapshot;
  readonly retrieval: RetrievalSnapshot;
  readonly validation: ValidationSnapshot;
}

export interface ChunkInspection {
  readonly chunk_index: number;
  readonly page_start: number;
  readonly page_end: number;
  readonly character_count: number;
  readonly embedding_model: string;
  readonly content_hash_prefix: string;
  readonly text: string;
  /** Measured from the stored text, not read off the configured setting. */
  readonly overlap_with_previous: number;
}

export interface DocumentChunkInspection {
  readonly document_id: string;
  readonly filename: string;
  readonly pagination_fidelity: string;
  readonly chunk_count: number;
  readonly configured_size_chars: number;
  readonly configured_overlap_chars: number;
  readonly chunks: readonly ChunkInspection[];
}

export interface ProbeHit {
  readonly rank: number;
  readonly chunk_index: number;
  readonly document_id: string;
  readonly document_filename: string;
  readonly page_start: number;
  readonly page_end: number;
  readonly distance: number | null;
  readonly score: number | null;
  readonly snippet: string;
}

export interface ProbeArm {
  readonly arm: string;
  readonly abstained: boolean;
  readonly hits: readonly ProbeHit[];
}

export interface ProbeFusedHit {
  readonly rank: number;
  readonly chunk_index: number;
  readonly document_id: string;
  readonly document_filename: string;
  readonly fused_score: number;
  readonly ranks: Readonly<Record<string, number>>;
  readonly snippet: string;
}

export interface ProbePass {
  readonly query: string;
  readonly arms: readonly ProbeArm[];
  readonly weights: Readonly<Record<string, number>>;
  readonly fused: readonly ProbeFusedHit[];
}

export interface RetrievalProbeResponse {
  readonly question: string;
  readonly query_class: string | null;
  readonly strategy: string;
  readonly attempts: number;
  readonly grade: string;
  readonly grade_reason: string;
  readonly kept_query: string;
  readonly passes: readonly ProbePass[];
}

/** What the arms are called in the UI, matching the chat's citation chips. */
const ARM_LABELS: Readonly<Record<string, string>> = {
  vector: "meaning",
  keyword: "keyword",
  fuzzy: "near-spelling",
};

export function armLabel(arm: string): string {
  return ARM_LABELS[arm] ?? arm;
}

/**
 * Did this pass get discarded?
 *
 * A reformulated attempt is kept only when it grades strictly better, so a
 * trace can contain a pass whose query is not the one that produced the
 * answer. That pass is usually the interesting one.
 */
export function passWasKept(
  response: RetrievalProbeResponse,
  pass: ProbePass,
): boolean {
  return pass.query === response.kept_query;
}

/**
 * The overlap a chunk actually carries, as a fraction of the configured
 * maximum. The splitter takes a real break point early where it can, so this
 * is normally below 1.
 */
export function overlapRatio(
  chunk: ChunkInspection,
  configured: number,
): number {
  if (configured <= 0) {
    return 0;
  }
  return chunk.overlap_with_previous / configured;
}
