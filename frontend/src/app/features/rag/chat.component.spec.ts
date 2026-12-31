import { provideHttpClient } from "@angular/common/http";
import {
  HttpTestingController,
  provideHttpClientTesting,
} from "@angular/common/http/testing";
import { provideZonelessChangeDetection } from "@angular/core";
import { ComponentFixture, TestBed } from "@angular/core/testing";
import { provideRouter } from "@angular/router";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { AuthService } from "@core/services/auth.service";
import { ProjectIndexStatus, RagMessage } from "@models/rag.models";
import { ChatComponent } from "./chat.component";

class FakeAuthService {
  private granted = new Set<string>();
  readonly user = () => null;
  readonly activeOrganization = () => null;
  grant(...permissions: string[]): void {
    this.granted = new Set(permissions);
  }
  can(permission: string): boolean {
    return this.granted.has(permission);
  }
  token(): string | null {
    return null;
  }
}

const tick = (): Promise<void> =>
  new Promise((resolve) => setTimeout(resolve, 0));

const READY_STATUS: ProjectIndexStatus = {
  project_id: "p1",
  chunk_count: 42,
  indexed_documents: 2,
  pending_documents: 0,
  stalled_documents: 0,
  failed_documents: 0,
  embedding_model: "sentence-transformers/all-mpnet-base-v2",
  semantic: true,
};

function answer(overrides: Partial<RagMessage> = {}): RagMessage {
  return {
    id: "m2",
    role: "assistant",
    content: "The refund window is thirty calendar days. [1]",
    status: "answered",
    model: "mock:deterministic-v1",
    embedding_model: "hashed-bow-v1",
    latency_ms: 12,
    prompt_tokens: null,
    completion_tokens: null,
    error_message: null,
    retrieval_query: null,
    retrieval_attempts: 1,
    retrieval_strategy: "hybrid-rrf",
    retrieval_grade_reason: null,
    query_class: "conceptual",
    created_at: "2026-01-01T00:00:00Z",
    citations: [
      {
        ordinal: 1,
        document_id: "d1",
        document_filename: "payments-srs.pdf",
        page_start: 2,
        page_end: 2,
        pagination_fidelity: "exact",
        snippet: "REQ-010 The refund window shall be thirty calendar days.",
        distance: 0.17,
        retrieval_sources: "vector,keyword",
        support: "supported",
        support_detail: null,
      },
    ],
    ...overrides,
  };
}

describe("ChatComponent", () => {
  let fixture: ComponentFixture<ChatComponent>;
  let httpMock: HttpTestingController;
  let auth: FakeAuthService;

  beforeEach(() => {
    auth = new FakeAuthService();
    TestBed.configureTestingModule({
      imports: [ChatComponent],
      providers: [
        provideZonelessChangeDetection(),
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: AuthService, useValue: auth },
      ],
    });
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => httpMock.verify({ ignoreCancelled: true }));

  async function render(
    status: ProjectIndexStatus = READY_STATUS,
  ): Promise<HTMLElement> {
    fixture = TestBed.createComponent(ChatComponent);
    fixture.componentRef.setInput("id", "p1");
    await fixture.whenStable();

    httpMock.expectOne("/api/v1/projects/p1/rag/status").flush(status);
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/rag/conversations")
      .flush({ items: [], total: 0, limit: 25, offset: 0 });

    await tick();
    await fixture.whenStable();
    return fixture.nativeElement as HTMLElement;
  }

  async function ask(question: string, response: object): Promise<HTMLElement> {
    const element = fixture.nativeElement as HTMLElement;
    const textarea = element.querySelector("textarea") as HTMLTextAreaElement;
    textarea.value = question;
    textarea.dispatchEvent(new Event("input"));
    await fixture.whenStable();

    (element.querySelector(".composer button") as HTMLButtonElement).click();
    await fixture.whenStable();

    httpMock.expectOne("/api/v1/projects/p1/rag/ask").flush(response);
    await tick();
    await fixture.whenStable();
    return element;
  }

  it("loads the project it was given rather than reading the route itself", async () => {
    // Route inputs bind after construction. Reading id() in the constructor
    // would send `undefined` to the API.
    const element = await render();
    expect(element.textContent).toContain("Ask the documents");
  });

  it("shows the answer with a citation naming the document and page", async () => {
    auth.grant("rag:query");
    await render();

    const element = await ask("How long is the refund window?", {
      conversation_id: "c1",
      question: {
        id: "m1",
        role: "user",
        content: "How long is the refund window?",
        status: null,
        model: null,
        embedding_model: null,
        latency_ms: null,
        prompt_tokens: null,
        completion_tokens: null,
        error_message: null,
        created_at: "2026-01-01T00:00:00Z",
        citations: [],
      },
      answer: answer(),
      status: "answered",
      grounded: true,
      retrieved: 3,
    });

    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/rag/conversations")
      .flush({ items: [], total: 0, limit: 25, offset: 0 });

    expect(element.textContent).toContain("thirty calendar days");
    expect(element.textContent).toContain("payments-srs.pdf");
    expect(element.textContent).toContain("p. 2");
  });

  it("hedges a page number the extractor could only approximate", async () => {
    // The whole point of carrying fidelity through four layers: a DOCX page
    // number must not be rendered with a PDF's confidence.
    auth.grant("rag:query");
    await render();

    const element = await ask("Where is that defined?", {
      conversation_id: "c1",
      question: answer({ id: "m1", role: "user", citations: [] }),
      answer: answer({
        citations: [
          {
            ordinal: 1,
            document_id: "d1",
            document_filename: "brief.docx",
            page_start: 3,
            page_end: 4,
            pagination_fidelity: "approximate",
            snippet: "A relevant passage.",
            distance: 0.3,
            retrieval_sources: "fuzzy",
            support: "unchecked",
            support_detail: null,
          },
        ],
      }),
      status: "answered",
      grounded: true,
      retrieved: 1,
    });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/rag/conversations")
      .flush({ items: [], total: 0, limit: 25, offset: 0 });

    expect(element.textContent).toContain("pp. 3–4 (approximate)");
  });

  it("says so when it searched for something other than what was typed", async () => {
    // Silently answering a different question is what makes a retrieval
    // system feel untrustworthy, even when the different question was better.
    auth.grant("rag:query");
    await render();

    const element = await ask("How long is the refnud window?", {
      conversation_id: "c1",
      question: answer({ id: "m1", role: "user", citations: [] }),
      answer: answer({
        retrieval_query: "refund window",
        retrieval_attempts: 2,
      }),
      status: "answered",
      grounded: true,
      retrieved: 3,
    });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/rag/conversations")
      .flush({ items: [], total: 0, limit: 25, offset: 0 });

    expect(element.textContent).toContain("Searched for");
    expect(element.textContent).toContain("refund window");
  });

  it("stays quiet about the query when the typed one was used", async () => {
    auth.grant("rag:query");
    await render();

    const element = await ask("How long is the refund window?", {
      conversation_id: "c1",
      question: answer({ id: "m1", role: "user", citations: [] }),
      answer: answer({ retrieval_query: "refund window", retrieval_attempts: 1 }),
      status: "answered",
      grounded: true,
      retrieved: 3,
    });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/rag/conversations")
      .flush({ items: [], total: 0, limit: 25, offset: 0 });

    expect(element.textContent).not.toContain("Searched for");
  });

  it("names how each passage was found, in words rather than wire names", async () => {
    auth.grant("rag:query");
    await render();

    const element = await ask("What is REQ-010?", {
      conversation_id: "c1",
      question: answer({ id: "m1", role: "user", citations: [] }),
      answer: answer(),
      status: "answered",
      grounded: true,
      retrieved: 1,
    });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/rag/conversations")
      .flush({ items: [], total: 0, limit: 25, offset: 0 });

    // The fixture citation carries "vector,keyword".
    expect(element.textContent).toContain("meaning");
    expect(element.textContent).toContain("keyword");
  });

  it("explains a refusal instead of just declaring one", async () => {
    // Phase 4 showed a bare "Not enough evidence", which told a user
    // nothing they could act on.
    auth.grant("rag:query");
    await render();

    const element = await ask("What is the airspeed of a swallow?", {
      conversation_id: "c1",
      question: answer({ id: "m1", role: "user", citations: [] }),
      answer: answer({
        content: "I could not find that in these documents.",
        status: "insufficient_evidence",
        citations: [],
        retrieval_grade_reason: "no passage matched the question's terms",
      }),
      status: "insufficient_evidence",
      grounded: false,
      retrieved: 0,
    });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/rag/conversations")
      .flush({ items: [], total: 0, limit: 25, offset: 0 });

    expect(element.textContent).toContain("Not enough evidence");
    expect(element.textContent).toContain(
      "no passage matched the question's terms",
    );
  });

  it("warns when a passage does not back the claim citing it", async () => {
    // The failure a reader cannot detect unaided: a confident sentence, a
    // real citation, and a figure the passage never states.
    auth.grant("rag:query");
    await render();

    const element = await ask("How long is the refund window?", {
      conversation_id: "c1",
      question: answer({ id: "m1", role: "user", citations: [] }),
      answer: answer({
        content: "The refund window is 14 calendar days. [1]",
        citations: [
          {
            ordinal: 1,
            document_id: "d1",
            document_filename: "payments-srs.pdf",
            page_start: 2,
            page_end: 2,
            pagination_fidelity: "exact",
            snippet: "REQ-010 The refund window shall be thirty calendar days.",
            distance: 0.17,
            retrieval_sources: "vector",
            support: "unsupported",
            support_detail: "This passage does not contain 14.",
          },
        ],
      }),
      status: "answered",
      grounded: true,
      retrieved: 1,
    });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/rag/conversations")
      .flush({ items: [], total: 0, limit: 25, offset: 0 });

    expect(element.textContent).toContain("not supported");
    expect(element.textContent).toContain("does not contain 14");
  });

  it("does not decorate a citation nobody could check", async () => {
    // "unchecked" is not an accusation. Flagging it would train the reader
    // to ignore the flag that means something.
    auth.grant("rag:query");
    await render();

    const element = await ask("Where is that defined?", {
      conversation_id: "c1",
      question: answer({ id: "m1", role: "user", citations: [] }),
      answer: answer({
        citations: [
          {
            ordinal: 1,
            document_id: "d1",
            document_filename: "brief.docx",
            page_start: 3,
            page_end: 3,
            pagination_fidelity: "exact",
            snippet: "A relevant passage.",
            distance: 0.3,
            retrieval_sources: "vector",
            support: "unchecked",
            support_detail: null,
          },
        ],
      }),
      status: "answered",
      grounded: true,
      retrieved: 1,
    });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/rag/conversations")
      .flush({ items: [], total: 0, limit: 25, offset: 0 });

    expect(element.textContent).not.toContain("not supported");
  });

  it("leaves a supported citation unmarked", async () => {
    auth.grant("rag:query");
    await render();

    const element = await ask("How long is the refund window?", {
      conversation_id: "c1",
      question: answer({ id: "m1", role: "user", citations: [] }),
      answer: answer(),
      status: "answered",
      grounded: true,
      retrieved: 1,
    });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/rag/conversations")
      .flush({ items: [], total: 0, limit: 25, offset: 0 });

    expect(element.textContent).not.toContain("not supported");
  });

  it("labels an answer that cited nothing", async () => {
    auth.grant("rag:query");
    await render();

    const element = await ask("Something vague", {
      conversation_id: "c1",
      question: answer({ id: "m1", role: "user", citations: [] }),
      answer: answer({ content: "An answer with no markers at all." }),
      status: "answered",
      grounded: false,
      retrieved: 2,
    });
    httpMock
      .expectOne((r) => r.url === "/api/v1/projects/p1/rag/conversations")
      .flush({ items: [], total: 0, limit: 25, offset: 0 });

    expect(element.textContent).toContain("Uncited");
  });

  it("says there is nothing to search before anything is indexed", async () => {
    const element = await render({ ...READY_STATUS, chunk_count: 0 });

    expect(element.textContent).toContain(
      "Nothing in this project has been indexed yet",
    );
  });

  it("promises completion only for documents that are genuinely in flight", async () => {
    const element = await render({
      ...READY_STATUS,
      chunk_count: 0,
      pending_documents: 2,
    });

    expect(element.textContent).toContain("still processing");
    expect(element.textContent).toContain("once they finish");
  });

  it("does not promise completion for documents that will never finish", async () => {
    // The bug: stranded documents were counted as pending and rendered as
    // "still processing -- questions will work once they finish". Nothing
    // was processing and nothing would ever finish.
    const element = await render({
      ...READY_STATUS,
      chunk_count: 0,
      pending_documents: 0,
      stalled_documents: 3,
    });

    expect(element.textContent).not.toContain("still processing");
    expect(element.textContent).not.toContain("once they finish");
    expect(element.textContent).toContain("never indexed");
  });

  it("flags stranded documents even once other documents are searchable", async () => {
    // Partial corpora are the dangerous case: answers look fine while the
    // document the user is asking about is silently absent.
    const element = await render({ ...READY_STATUS, stalled_documents: 1 });

    expect(element.textContent).toContain("never indexed");
    expect(element.textContent).toContain("cannot cite them");
  });

  it("warns when the offline embedding backend is in use", async () => {
    // Results from the lexical stand-in are not what the real model would
    // return, and the user is the one who has to know that.
    const element = await render({
      ...READY_STATUS,
      semantic: false,
      embedding_model: "hashed-bow-v1",
    });

    expect(element.textContent).toContain("offline embedding backend");
    expect(element.textContent).toContain("hashed-bow-v1");
  });

  it("disables the composer for a role that may read but not ask", async () => {
    const element = await render();

    const textarea = element.querySelector("textarea") as HTMLTextAreaElement;
    expect(textarea.disabled).toBe(true);
    expect(element.textContent).toContain("not start one");
  });
});
