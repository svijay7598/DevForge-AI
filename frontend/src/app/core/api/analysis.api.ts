import { HttpClient, HttpParams } from "@angular/common/http";
import { Injectable, inject } from "@angular/core";
import { Observable } from "rxjs";

import { environment } from "@env/environment";
import {
  AnalysisRun,
  AnalysisRunList,
  ClarificationQuestion,
  Finding,
  FindingKind,
  FindingList,
  QuestionList,
  StartAnalysisResponse,
} from "@models/findings.models";
import { Requirement } from "@models/requirements.models";

/**
 * Typed façade over the requirement analysis endpoints.
 *
 * Runs are started per project; everything else is addressed by its own id,
 * so a link to a finding does not have to carry the project it belongs to.
 * Every call is re-authorised server-side — the permission checks in the UI
 * decide what to render, never what is allowed.
 */
@Injectable({ providedIn: "root" })
export class AnalysisApi {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiBaseUrl}/api/v1`;

  /**
   * Queue an analysis run over the project's latest extraction.
   *
   * Returns immediately; the work happens in a worker, so poll {@link run}
   * until it settles. `queued: false` means the run was recorded but never
   * reached the broker, which the UI must report rather than spin on.
   */
  startRun(projectId: string): Observable<StartAnalysisResponse> {
    return this.http.post<StartAnalysisResponse>(
      `${this.base}/projects/${projectId}/analysis/runs`,
      {},
    );
  }

  runs(projectId: string): Observable<AnalysisRunList> {
    return this.http.get<AnalysisRunList>(
      `${this.base}/projects/${projectId}/analysis/runs`,
    );
  }

  run(runId: string): Observable<AnalysisRun> {
    return this.http.get<AnalysisRun>(`${this.base}/analysis/runs/${runId}`);
  }

  findings(
    runId: string,
    filters: { kind?: FindingKind } = {},
  ): Observable<FindingList> {
    let params = new HttpParams();
    if (filters.kind) {
      params = params.set("kind", filters.kind);
    }
    return this.http.get<FindingList>(
      `${this.base}/analysis/runs/${runId}/findings`,
      { params },
    );
  }

  questions(runId: string): Observable<QuestionList> {
    return this.http.get<QuestionList>(
      `${this.base}/analysis/runs/${runId}/questions`,
    );
  }

  accept(findingId: string, note?: string): Observable<Finding> {
    return this.http.post<Finding>(
      `${this.base}/analysis/findings/${findingId}/accept`,
      { note: note ?? null },
    );
  }

  dismiss(findingId: string, note?: string): Observable<Finding> {
    return this.http.post<Finding>(
      `${this.base}/analysis/findings/${findingId}/dismiss`,
      { note: note ?? null },
    );
  }

  /** Records the answer, who gave it and when. Writes nothing else. */
  answer(
    questionId: string,
    answer: string,
  ): Observable<ClarificationQuestion> {
    return this.http.post<ClarificationQuestion>(
      `${this.base}/analysis/questions/${questionId}/answer`,
      { answer },
    );
  }

  dismissQuestion(questionId: string): Observable<ClarificationQuestion> {
    return this.http.post<ClarificationQuestion>(
      `${this.base}/analysis/questions/${questionId}/dismiss`,
      {},
    );
  }

  /**
   * Turn an answered question into a requirement.
   *
   * Deliberately a separate call from {@link answer}: a sentence typed into
   * a box and a requirement the platform generates code from should not be
   * the same keystroke. What it creates is `proposed` and marked `human`.
   */
  promote(questionId: string, statement?: string): Observable<Requirement> {
    return this.http.post<Requirement>(
      `${this.base}/analysis/questions/${questionId}/promote`,
      { statement: statement ?? null },
    );
  }
}
