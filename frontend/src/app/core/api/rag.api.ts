import { HttpClient, HttpParams } from "@angular/common/http";
import { Injectable, inject } from "@angular/core";
import { Observable } from "rxjs";

import { environment } from "@env/environment";
import {
  AskRequest,
  AskResponse,
  Conversation,
  ConversationListResponse,
  ProjectIndexStatus,
} from "@models/rag.models";

/**
 * Typed façade over the retrieval endpoints.
 *
 * Features never inject `HttpClient` themselves, so the URL shapes and the
 * response types live in exactly one place and a backend rename is a
 * compile error rather than a runtime 404.
 */
@Injectable({ providedIn: "root" })
export class RagApi {
  private readonly http = inject(HttpClient);
  private readonly root = `${environment.apiBaseUrl}/api/v1`;

  private projectBase(projectId: string): string {
    return `${this.root}/projects/${projectId}/rag`;
  }

  ask(projectId: string, payload: AskRequest): Observable<AskResponse> {
    return this.http.post<AskResponse>(
      `${this.projectBase(projectId)}/ask`,
      payload,
    );
  }

  indexStatus(projectId: string): Observable<ProjectIndexStatus> {
    return this.http.get<ProjectIndexStatus>(
      `${this.projectBase(projectId)}/status`,
    );
  }

  listConversations(
    projectId: string,
    options: { limit?: number; offset?: number } = {},
  ): Observable<ConversationListResponse> {
    let params = new HttpParams();
    if (options.limit !== undefined) {
      params = params.set("limit", String(options.limit));
    }
    if (options.offset !== undefined) {
      params = params.set("offset", String(options.offset));
    }
    return this.http.get<ConversationListResponse>(
      `${this.projectBase(projectId)}/conversations`,
      { params },
    );
  }

  getConversation(conversationId: string): Observable<Conversation> {
    return this.http.get<Conversation>(
      `${this.root}/rag/conversations/${conversationId}`,
    );
  }

  deleteConversation(conversationId: string): Observable<void> {
    return this.http.delete<void>(
      `${this.root}/rag/conversations/${conversationId}`,
    );
  }
}
