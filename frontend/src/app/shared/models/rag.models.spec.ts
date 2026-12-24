import { describe, expect, it } from "vitest";

import { Citation, isAnswerable, pageLabel, pageQualifier } from "./rag.models";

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
