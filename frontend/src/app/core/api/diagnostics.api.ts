import { HttpClient } from "@angular/common/http";
import { Injectable, inject } from "@angular/core";
import { Observable } from "rxjs";

import { environment } from "@env/environment";
import {
  DocumentChunkInspection,
  PipelineSnapshot,
  RetrievalProbeResponse,
} from "@models/diagnostics.models";

/**
 * Typed façade over the owner-only diagnostics endpoints.
 *
 * Every one of these is refused server-side without `rag:inspect`. The
 * route guard and the hidden nav item are conveniences so a user who cannot
 * use the page does not find it; they are not the enforcement.
 */
@Injectable({ providedIn: "root" })
export class DiagnosticsApi {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiBaseUrl}/api/v1/diagnostics`;

  pipeline(): Observable<PipelineSnapshot> {
    return this.http.get<PipelineSnapshot>(`${this.base}/pipeline`);
  }

  documentChunks(documentId: string): Observable<DocumentChunkInspection> {
    return this.http.get<DocumentChunkInspection>(
      `${this.base}/documents/${documentId}/chunks`,
    );
  }

  /** Runs real retrieval. Costs an embedding call; records nothing. */
  probe(
    projectId: string,
    question: string,
  ): Observable<RetrievalProbeResponse> {
    return this.http.post<RetrievalProbeResponse>(
      `${this.base}/projects/${projectId}/retrieval-probe`,
      { question },
    );
  }
}
