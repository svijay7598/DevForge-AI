import { provideHttpClient } from "@angular/common/http";
import {
  HttpTestingController,
  provideHttpClientTesting,
} from "@angular/common/http/testing";
import { provideZonelessChangeDetection } from "@angular/core";
import { ComponentFixture, TestBed } from "@angular/core/testing";
import { provideRouter } from "@angular/router";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import {
  DocumentChunkInspection,
  PipelineSnapshot,
  RetrievalProbeResponse,
} from "@models/diagnostics.models";
import { RagPipelineComponent } from "./rag-pipeline.component";

const tick = (): Promise<void> =>
  new Promise((resolve) => setTimeout(resolve, 0));

const CONFIG: PipelineSnapshot = {
  chunking: {
    size_chars: 1200,
    overlap_chars: 150,
    min_chars: 80,
    break_candidates: ["\n\n", "\n", ". ", " "],
    max_break_lookback: 0.35,
    strategy: "page-aware character windows",
  },
  embedding: {
    backend: "azure-openai",
    model: "azure-openai:text-embedding-3-small:768",
    configured_model: "sentence-transformers/all-mpnet-base-v2",
    dimensions: 768,
    batch_size: 16,
    semantic: true,
    max_distance: 0.6,
  },
  retrieval: {
    hybrid_enabled: true,
    arms: ["vector", "keyword", "fuzzy"],
    top_k: 6,
    candidate_multiplier: 4,
    fusion_k: 60,
    fuzzy_min_similarity: 0.4,
    vocabulary_min_similarity: 0.4,
    max_attempts: 2,
    routing_enabled: true,
    lexical_arm_weight: 1.5,
    llm_rerank: false,
    max_distance: null,
  },
  validation: { enabled: true, llm_validation: false, min_overlap: 0.5 },
};

const CHUNKS: DocumentChunkInspection = {
  document_id: "d1",
  filename: "srs_payments.pdf",
  pagination_fidelity: "exact",
  chunk_count: 2,
  configured_size_chars: 1200,
  configured_overlap_chars: 150,
  chunks: [
    {
      chunk_index: 0,
      page_start: 1,
      page_end: 1,
      character_count: 1180,
      embedding_model: "azure-openai:text-embedding-3-small:768",
      content_hash_prefix: "aaaabbbbcccc",
      text: "Refund policy preamble.",
      overlap_with_previous: 0,
    },
    {
      chunk_index: 1,
      page_start: 1,
      page_end: 2,
      character_count: 1195,
      embedding_model: "azure-openai:text-embedding-3-small:768",
      content_hash_prefix: "ddddeeeeffff",
      text: "REQ-010 The refund window shall be thirty calendar days.",
      overlap_with_previous: 96,
    },
  ],
};

const PROBE: RetrievalProbeResponse = {
  question: "What does REQ-010 say?",
  query_class: "lexical",
  strategy: "hybrid-rrf+lexical",
  attempts: 1,
  grade: "sufficient",
  grade_reason: "two arms agreed on the top passage",
  kept_query: "What does REQ-010 say?",
  passes: [
    {
      query: "What does REQ-010 say?",
      weights: { keyword: 1.5 },
      arms: [
        {
          arm: "vector",
          abstained: false,
          hits: [
            {
              rank: 1,
              chunk_index: 3,
              document_id: "d1",
              document_filename: "srs_payments.pdf",
              page_start: 2,
              page_end: 2,
              distance: 0.41,
              score: null,
              snippet: "All data in transit shall use TLS 1.3…",
            },
          ],
        },
        {
          arm: "keyword",
          abstained: false,
          hits: [
            {
              rank: 1,
              chunk_index: 1,
              document_id: "d1",
              document_filename: "srs_payments.pdf",
              page_start: 1,
              page_end: 2,
              distance: null,
              score: 0.0331,
              snippet: "REQ-010 The refund window…",
            },
          ],
        },
        { arm: "fuzzy", abstained: true, hits: [] },
      ],
      fused: [
        {
          rank: 1,
          chunk_index: 1,
          document_id: "d1",
          document_filename: "srs_payments.pdf",
          fused_score: 0.04046,
          ranks: { keyword: 1, vector: 3 },
          snippet: "REQ-010 The refund window…",
        },
      ],
    },
  ],
};

describe("RagPipelineComponent", () => {
  let httpMock: HttpTestingController;
  let fixture: ComponentFixture<RagPipelineComponent>;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [RagPipelineComponent],
      providers: [
        provideZonelessChangeDetection(),
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
      ],
    });
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => httpMock.verify({ ignoreCancelled: true }));

  async function render(): Promise<HTMLElement> {
    fixture = TestBed.createComponent(RagPipelineComponent);
    await fixture.whenStable();

    httpMock.expectOne("/api/v1/diagnostics/pipeline").flush(CONFIG);
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects")
      .flush({ items: [{ id: "p1", name: "Payments", slug: "payments" }], total: 1 });

    await tick();
    await fixture.whenStable();
    return fixture.nativeElement as HTMLElement;
  }

  it("shows the configured values rather than hardcoded prose", async () => {
    const el = await render();
    const text = el.textContent ?? "";

    expect(text).toContain("1200");
    expect(text).toContain("text-embedding-3-small");
    expect(text).toContain("768");
    expect(text).toContain("60");
  });

  it("explains routing with the weight actually configured", async () => {
    const el = await render();

    expect(el.textContent).toContain("1.5");
    expect(el.textContent).toContain("lexical");
  });

  it("says so when a feature is switched off", async () => {
    /**
     * The page must describe the deployment it is running in, not the
     * defaults. A page that always claimed hybrid retrieval was on would
     * be worse than no page during an incident.
     */
    fixture = TestBed.createComponent(RagPipelineComponent);
    await fixture.whenStable();
    httpMock.expectOne("/api/v1/diagnostics/pipeline").flush({
      ...CONFIG,
      retrieval: { ...CONFIG.retrieval, hybrid_enabled: false, arms: ["vector"] },
    });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects")
      .flush({ items: [], total: 0 });
    await tick();
    await fixture.whenStable();

    const text = (fixture.nativeElement as HTMLElement).textContent ?? "";
    expect(text).toContain("Hybrid retrieval is switched off");
  });

  it("names the model actually embedding, not the setting", async () => {
    /**
     * The bug the first live run of this page caught: with an Azure backend
     * and no EMBEDDING_MODEL set, the setting still held the
     * sentence-transformers default while Azure was doing the work.
     */
    const el = await render();

    expect(el.textContent).toContain("azure-openai:text-embedding-3-small:768");
  });

  it("says plainly when the configured model is being ignored", async () => {
    const el = await render();

    expect(el.textContent).toContain("setting ignored");
    expect(el.textContent).toContain("sentence-transformers/all-mpnet-base-v2");
  });

  it("does not cry wolf when the setting is the model in use", async () => {
    fixture = TestBed.createComponent(RagPipelineComponent);
    await fixture.whenStable();
    httpMock.expectOne("/api/v1/diagnostics/pipeline").flush({
      ...CONFIG,
      embedding: {
        ...CONFIG.embedding,
        model: "sentence-transformers/all-mpnet-base-v2",
        configured_model: "sentence-transformers/all-mpnet-base-v2",
      },
    });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects")
      .flush({ items: [], total: 0 });
    await tick();
    await fixture.whenStable();

    expect((fixture.nativeElement as HTMLElement).textContent).not.toContain(
      "setting ignored",
    );
  });

  it("warns when the embedding space carries no meaning", async () => {
    fixture = TestBed.createComponent(RagPipelineComponent);
    await fixture.whenStable();
    httpMock.expectOne("/api/v1/diagnostics/pipeline").flush({
      ...CONFIG,
      embedding: { ...CONFIG.embedding, semantic: false },
    });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects")
      .flush({ items: [], total: 0 });
    await tick();
    await fixture.whenStable();

    expect((fixture.nativeElement as HTMLElement).textContent).toContain(
      "not semantic",
    );
  });

  it("warns that the probe costs a real call", async () => {
    const el = await render();

    expect(el.querySelector(".cost-note")?.textContent).toContain(
      "embedding call",
    );
  });

  it("lists the chunks a document was split into", async () => {
    const el = await render();
    const component = fixture.componentInstance as unknown as {
      selectProject(id: string): Promise<void>;
      selectDocument(id: string): Promise<void>;
    };

    void component.selectProject("p1");
    await tick();
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/documents")
      .flush({
        items: [
          {
            id: "d1",
            filename: "srs_payments.pdf",
            indexing_status: "indexed",
          },
        ],
        total: 1,
      });
    await tick();

    void component.selectDocument("d1");
    await tick();
    httpMock
      .expectOne("/api/v1/diagnostics/documents/d1/chunks")
      .flush(CHUNKS);
    await tick();
    await fixture.whenStable();

    const text = el.textContent ?? "";
    expect(text).toContain("#0");
    expect(text).toContain("#1");
    // The measured overlap, not the configured 150.
    expect(text).toContain("96 shared with #0");
  });

  it("renders each arm's own ranking and the fused arithmetic", async () => {
    const el = await render();
    const component = fixture.componentInstance as unknown as {
      selectProject(id: string): Promise<void>;
      question: { set(value: string): void };
      runProbe(): Promise<void>;
    };

    void component.selectProject("p1");
    await tick();
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/documents")
      .flush({ items: [], total: 0 });
    await tick();

    component.question.set("What does REQ-010 say?");
    void component.runProbe();
    await tick();
    httpMock
      .expectOne("/api/v1/diagnostics/projects/p1/retrieval-probe")
      .flush(PROBE);
    await tick();
    await fixture.whenStable();

    const text = el.textContent ?? "";
    // Arms named as the chat names them.
    expect(text).toContain("meaning");
    expect(text).toContain("near-spelling");
    // The fused score, and which arms produced it — the whole point.
    expect(text).toContain("0.04046");
    expect(text).toContain("keyword #1");
    expect(text).toContain("meaning #3");
  });

  it("says when an arm found nothing instead of showing an empty table", async () => {
    const el = await render();
    const component = fixture.componentInstance as unknown as {
      selectProject(id: string): Promise<void>;
      question: { set(value: string): void };
      runProbe(): Promise<void>;
    };

    void component.selectProject("p1");
    await tick();
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/documents")
      .flush({ items: [], total: 0 });
    await tick();

    component.question.set("What does REQ-010 say?");
    void component.runProbe();
    await tick();
    httpMock
      .expectOne("/api/v1/diagnostics/projects/p1/retrieval-probe")
      .flush(PROBE);
    await tick();
    await fixture.whenStable();

    expect(el.textContent).toContain("found nothing");
  });
});
