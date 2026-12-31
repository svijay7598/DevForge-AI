import { describe, expect, it } from "vitest";

import {
  Citation,
  RagMessage,
  citationIsContradicted,
  isAnswerable,
  pageLabel,
  pageQualifier,
  retrievalSourceLabels,
  wasReformulated,
} from "./rag.models";

function citation(overrides: Partial<Citation> = {}): Citation {
  return {
    ordinal: 1,
    document_id: "d1",
    document_filename: "srs.pdf",
    page_start: 4,
    page_end: 4,
    pagination_fidelity: "exact",
    snippet: "The refund window is thirty calendar days.",
    distance: 0.21,
    retrieval_sources: "vector",
    support: "supported",
    support_detail: null,
    ...overrides,
  };
}

describe("pageLabel", () => {
  it("names a single page", () => {
    expect(pageLabel(citation())).toBe("p. 4");
  });

  it("names a range when a chunk crossed a page boundary", () => {
    // Saying "p. 4" here would send a reader looking for a sentence that is
    // actually on page 5.
    expect(pageLabel(citation({ page_start: 4, page_end: 5 }))).toBe("pp. 4–5");
  });
});

describe("pageQualifier", () => {
  it("adds nothing to a page number that is real", () => {
    expect(pageQualifier("exact")).toBe("");
  });

  it("hedges a page number derived from author page breaks", () => {
    expect(pageQualifier("approximate")).toBe(" (approximate)");
  });

  it("says plainly when the format has no pages at all", () => {
    expect(pageQualifier("none")).toBe(" (no page numbering)");
  });
});

describe("isAnswerable", () => {
  it("is false before anything has been indexed", () => {
    expect(isAnswerable(null)).toBe(false);
    expect(
      isAnswerable({
        project_id: "p1",
        chunk_count: 0,
        indexed_documents: 1,
        pending_documents: 0,
        stalled_documents: 0,
        failed_documents: 0,
        embedding_model: "hashed-bow-v1",
        semantic: false,
      }),
    ).toBe(false);
  });

  it("is true once there are chunks to search", () => {
    expect(
      isAnswerable({
        project_id: "p1",
        chunk_count: 12,
        indexed_documents: 1,
        pending_documents: 0,
        stalled_documents: 0,
        failed_documents: 0,
        embedding_model: "hashed-bow-v1",
        semantic: false,
      }),
    ).toBe(true);
  });
});

function message(overrides: Partial<RagMessage> = {}): RagMessage {
  return {
    id: "m1",
    role: "assistant",
    content: "An answer.",
    status: "answered",
    model: "mock:deterministic-v1",
    embedding_model: "hashed-bow-v1",
    latency_ms: 10,
    prompt_tokens: null,
    completion_tokens: null,
    error_message: null,
    retrieval_query: null,
    retrieval_attempts: 1,
    retrieval_strategy: "hybrid-rrf",
    retrieval_grade_reason: null,
    query_class: "conceptual",
    created_at: "2026-01-01T00:00:00Z",
    citations: [],
    ...overrides,
  };
}

describe("retrievalSourceLabels", () => {
  it("translates wire names into words a reader can act on", () => {
    expect(
      retrievalSourceLabels(citation({ retrieval_sources: "vector,keyword" })),
    ).toEqual(["meaning", "keyword"]);
  });

  it("explains a fuzzy match rather than leaving it as jargon", () => {
    expect(
      retrievalSourceLabels(citation({ retrieval_sources: "fuzzy" })),
    ).toEqual(["near-spelling"]);
  });

  it("has nothing to say when the backend sent nothing", () => {
    expect(retrievalSourceLabels(citation({ retrieval_sources: null }))).toEqual(
      [],
    );
  });

  it("passes an unrecognised arm through rather than dropping it", () => {
    // A future arm should appear as itself, not vanish from the UI.
    expect(
      retrievalSourceLabels(citation({ retrieval_sources: "graph" })),
    ).toEqual(["graph"]);
  });

  it("ignores the empty entries a trailing comma leaves behind", () => {
    expect(
      retrievalSourceLabels(citation({ retrieval_sources: "vector, ,keyword," })),
    ).toEqual(["meaning", "keyword"]);
  });
});

describe("wasReformulated", () => {
  it("is true only when a retry actually replaced the question", () => {
    expect(
      wasReformulated(
        message({ retrieval_attempts: 2, retrieval_query: "refund window" }),
      ),
    ).toBe(true);
  });

  it("is false for the ordinary single-pass answer", () => {
    expect(
      wasReformulated(
        message({ retrieval_attempts: 1, retrieval_query: "refund window" }),
      ),
    ).toBe(false);
  });

  it("is false for a message from before the field existed", () => {
    expect(wasReformulated(message({ retrieval_query: null }))).toBe(false);
  });
});

describe("citationIsContradicted", () => {
  it("warns only when a passage actually contradicts the claim", () => {
    expect(citationIsContradicted(citation({ support: "unsupported" }))).toBe(
      true,
    );
  });

  it("stays quiet when the passage supports the claim", () => {
    expect(citationIsContradicted(citation({ support: "supported" }))).toBe(
      false,
    );
  });

  it("stays quiet when nothing could be established", () => {
    // Flagging "we could not tell" would train the reader to ignore the
    // flag that means something.
    expect(citationIsContradicted(citation({ support: "unchecked" }))).toBe(
      false,
    );
  });

  it("stays quiet for a citation recorded before checking existed", () => {
    expect(citationIsContradicted(citation({ support: null }))).toBe(false);
  });
});
