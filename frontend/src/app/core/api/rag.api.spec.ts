import { provideHttpClient } from "@angular/common/http";
import {
  HttpTestingController,
  provideHttpClientTesting,
} from "@angular/common/http/testing";
import { provideZonelessChangeDetection } from "@angular/core";
import { TestBed } from "@angular/core/testing";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { RagApi } from "./rag.api";

describe("RagApi", () => {
  let api: RagApi;
  let httpMock: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
      ],
    });
    api = TestBed.inject(RagApi);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => httpMock.verify({ ignoreCancelled: true }));

  it("asks within a project", () => {
    api.ask("p1", { question: "What is the refund window?" }).subscribe();

    const request = httpMock.expectOne("/api/v1/projects/p1/rag/ask");
    expect(request.request.method).toBe("POST");
    expect(request.request.body).toEqual({
      question: "What is the refund window?",
    });
    request.flush({});
  });

  it("carries a conversation id when continuing a thread", () => {
    api
      .ask("p1", { question: "And encryption?", conversation_id: "c1" })
      .subscribe();

    const request = httpMock.expectOne("/api/v1/projects/p1/rag/ask");
    expect(request.request.body.conversation_id).toBe("c1");
    request.flush({});
  });

  it("reads a conversation by its own id, without the project", () => {
    api.getConversation("c1").subscribe();

    const request = httpMock.expectOne("/api/v1/rag/conversations/c1");
    expect(request.request.method).toBe("GET");
    request.flush({});
  });

  it("omits paging parameters that were not asked for", () => {
    api.listConversations("p1").subscribe();

    const request = httpMock.expectOne(
      (r) => r.url === "/api/v1/projects/p1/rag/conversations",
    );
    expect(request.request.params.keys()).toEqual([]);
    request.flush({ items: [], total: 0, limit: 50, offset: 0 });
  });

  it("fetches index status", () => {
    api.indexStatus("p1").subscribe();

    httpMock.expectOne("/api/v1/projects/p1/rag/status").flush({});
  });
});
