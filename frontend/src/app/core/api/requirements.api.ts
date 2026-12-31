import { HttpClient, HttpParams } from "@angular/common/http";
import { Injectable, inject } from "@angular/core";
import { Observable } from "rxjs";

import { environment } from "@env/environment";
import {
  EditRequirement,
  Requirement,
  RequirementList,
  RequirementStatus,
  RunList,
  ExtractionRun,
  StartRunResponse,
} from "@models/requirements.models";

/**
 * Typed façade over the requirement endpoints.
 *
 * Reads are project-scoped; a single requirement or run is addressed by its
 * own id, so a link to one does not have to carry the project it belongs
 * to. Every call is re-authorised server-side — the permission checks in
 * the UI decide what to render, never what is allowed.
 */
@Injectable({ providedIn: "root" })
export class RequirementsApi {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiBaseUrl}/api/v1`;

  /**
   * Queue an extraction run. Returns immediately.
   *
   * The work happens in a worker; poll {@link run} until it settles.
   * `queued: false` means the run was recorded but never reached the
   * broker, which the UI must report rather than spin on.
   */
  startRun(projectId: string): Observable<StartRunResponse> {
    return this.http.post<StartRunResponse>(
      `${this.base}/projects/${projectId}/requirements/runs`,
      {},
    );
  }

  runs(projectId: string): Observable<RunList> {
    return this.http.get<RunList>(
      `${this.base}/projects/${projectId}/requirements/runs`,
    );
  }

  run(runId: string): Observable<ExtractionRun> {
    return this.http.get<ExtractionRun>(
      `${this.base}/requirements/runs/${runId}`,
    );
  }

  list(
    projectId: string,
    filters: { status?: RequirementStatus; runId?: string } = {},
  ): Observable<RequirementList> {
    let params = new HttpParams();
    if (filters.status) {
      params = params.set("status", filters.status);
    }
    if (filters.runId) {
      params = params.set("run_id", filters.runId);
    }
    return this.http.get<RequirementList>(
      `${this.base}/projects/${projectId}/requirements`,
      { params },
    );
  }

  get(requirementId: string): Observable<Requirement> {
    return this.http.get<Requirement>(
      `${this.base}/requirements/${requirementId}`,
    );
  }

  approve(requirementId: string, note?: string): Observable<Requirement> {
    return this.http.post<Requirement>(
      `${this.base}/requirements/${requirementId}/approve`,
      { note: note ?? null },
    );
  }

  reject(requirementId: string, note?: string): Observable<Requirement> {
    return this.http.post<Requirement>(
      `${this.base}/requirements/${requirementId}/reject`,
      { note: note ?? null },
    );
  }

  /** Amends wording and classification. Cannot touch the evidence. */
  edit(
    requirementId: string,
    changes: EditRequirement,
  ): Observable<Requirement> {
    return this.http.patch<Requirement>(
      `${this.base}/requirements/${requirementId}`,
      changes,
    );
  }
}
