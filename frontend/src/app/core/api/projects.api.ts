import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { environment } from '@env/environment';
import {
  DashboardStats,
  Project,
  ProjectCreateRequest,
  ProjectListQuery,
  ProjectListResponse,
  ProjectMember,
  ProjectRole,
  ProjectUpdateRequest,
} from '@models/project.models';

/** Typed façade over /api/v1/projects. */
@Injectable({ providedIn: 'root' })
export class ProjectsApi {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiBaseUrl}/api/v1/projects`;

  list(query: ProjectListQuery = {}): Observable<ProjectListResponse> {
    let params = new HttpParams();
    if (query.status) {
      params = params.set('status', query.status);
    }
    // A blank search box must not become `?search=`, which the API would
    // treat as a filter matching everything with an empty name.
    if (query.search?.trim()) {
      params = params.set('search', query.search.trim());
    }
    if (query.limit !== undefined) {
      params = params.set('limit', String(query.limit));
    }
    if (query.offset !== undefined) {
      params = params.set('offset', String(query.offset));
    }
    return this.http.get<ProjectListResponse>(this.base, { params });
  }

  stats(): Observable<DashboardStats> {
    return this.http.get<DashboardStats>(`${this.base}/stats`);
  }

  get(id: string): Observable<Project> {
    return this.http.get<Project>(`${this.base}/${id}`);
  }

  create(payload: ProjectCreateRequest): Observable<Project> {
    return this.http.post<Project>(this.base, payload);
  }

  update(id: string, payload: ProjectUpdateRequest): Observable<Project> {
    return this.http.put<Project>(`${this.base}/${id}`, payload);
  }

  /** Soft delete — the API archives rather than destroys. */
  remove(id: string): Observable<void> {
    return this.http.delete<void>(`${this.base}/${id}`);
  }

  addMember(
    projectId: string,
    userId: string,
    role: ProjectRole,
  ): Observable<ProjectMember> {
    return this.http.post<ProjectMember>(`${this.base}/${projectId}/members`, {
      user_id: userId,
      role,
    });
  }

  removeMember(projectId: string, userId: string): Observable<void> {
    return this.http.delete<void>(
      `${this.base}/${projectId}/members/${userId}`,
    );
  }
}
