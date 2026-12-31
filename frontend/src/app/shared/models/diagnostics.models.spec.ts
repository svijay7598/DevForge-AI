import { describe, expect, it } from 'vitest';

import {
  ChunkInspection,
  EmbeddingSnapshot,
  ProbePass,
  RetrievalProbeResponse,
  armLabel,
  modelSettingIsIgnored,
  overlapRatio,
  passWasKept,
} from './diagnostics.models';

function chunk(overlap: number): ChunkInspection {
  return {
    chunk_index: 1,
    page_start: 1,
    page_end: 2,
    character_count: 1200,
    embedding_model: 'azure-openai:text-embedding-3-small:768',
    content_hash_prefix: 'abc123def456',
    text: 'passage',
    overlap_with_previous: overlap,
  };
}

function pass(query: string): ProbePass {
  return { query, arms: [], weights: {}, fused: [] };
}

function response(kept: string, queries: readonly string[]): RetrievalProbeResponse {
  return {
    question: queries[0] ?? kept,
    query_class: 'lexical',
    strategy: 'hybrid-rrf+lexical',
    attempts: queries.length,
    grade: 'sufficient',
    grade_reason: 'all three arms agreed',
    kept_query: kept,
    passes: queries.map(pass),
  };
}

describe('armLabel', () => {
  it('uses the same names the chat shows on a citation', () => {
    // A reader who sees "near-spelling" on a citation must find the same
    // word here, or the two screens are describing different systems.
    expect(armLabel('vector')).toBe('meaning');
    expect(armLabel('keyword')).toBe('keyword');
    expect(armLabel('fuzzy')).toBe('near-spelling');
  });

  it('passes an unknown arm through rather than hiding it', () => {
    expect(armLabel('future-arm')).toBe('future-arm');
  });
});

describe('passWasKept', () => {
  it('marks the single pass of an unretried question as kept', () => {
    const result = response('refund window', ['refund window']);

    expect(passWasKept(result, result.passes[0])).toBe(true);
  });

  it('marks a discarded rewrite as not kept', () => {
    // The retry ran and lost: the original wording stands. That pass is
    // precisely the one a reader wants flagged.
    const result = response('refnud window', ['refnud window', 'refund window']);

    expect(passWasKept(result, result.passes[0])).toBe(true);
    expect(passWasKept(result, result.passes[1])).toBe(false);
  });

  it('marks a winning rewrite as the kept one', () => {
    const result = response('refund window', ['refnud window', 'refund window']);

    expect(passWasKept(result, result.passes[0])).toBe(false);
    expect(passWasKept(result, result.passes[1])).toBe(true);
  });
});

describe('overlapRatio', () => {
  it('reports the measured overlap against the configured maximum', () => {
    expect(overlapRatio(chunk(75), 150)).toBe(0.5);
  });

  it('is 1 when the splitter took the full window', () => {
    expect(overlapRatio(chunk(150), 150)).toBe(1);
  });

  it('is 0 when a chunk shares nothing with its predecessor', () => {
    expect(overlapRatio(chunk(0), 150)).toBe(0);
  });

  it('does not divide by zero when overlap is switched off', () => {
    expect(overlapRatio(chunk(0), 0)).toBe(0);
  });
});

describe('modelSettingIsIgnored', () => {
  function embedding(model: string, configured: string): EmbeddingSnapshot {
    return {
      backend: 'azure-openai',
      model,
      configured_model: configured,
      dimensions: 768,
      batch_size: 16,
      semantic: true,
      max_distance: 0.6,
    };
  }

  it('is true when the backend names its own model', () => {
    expect(
      modelSettingIsIgnored(
        embedding(
          'azure-openai:text-embedding-3-small:768',
          'sentence-transformers/all-mpnet-base-v2',
        ),
      ),
    ).toBe(true);
  });

  it('is false when the setting is what is actually running', () => {
    expect(
      modelSettingIsIgnored(
        embedding('hashed-bow-v1', 'hashed-bow-v1'),
      ),
    ).toBe(false);
  });
});
