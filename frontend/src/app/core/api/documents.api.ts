import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { environment } from '@env/environment';
import {
  DocumentDetail,
  DocumentKind,
  DocumentListQuery,
  DocumentListResponse,
  DocumentPagesResponse,
  DocumentStats,
  ProcessingJob,
} from '@models/document.models';

/**
 * Typed façade over the document endpoints.
 *
 * Two shapes, because the API has two: uploads and listings hang off a
 * project, while a document is addressable on its own once it exists.
 */
@Injectable({ providedIn: 'root' })
export class DocumentsApi {
  private readonly http = inject(HttpClient);
  private readonly root = `${environment.apiBaseUrl}/api/v1`;

  private projectBase(projectId: string): string {
    return `${this.root}/projects/${projectId}/documents`;
  }

  private documentBase(documentId: string): string {
    return `${this.root}/documents/${documentId}`;
  }

  list(
    projectId: string,
    query: DocumentListQuery = {},
  ): Observable<DocumentListResponse> {
    let params = new HttpParams();
    if (query.status) {
      params = params.set('status', query.status);
    }
    if (query.kind) {
      params = params.set('kind', query.kind);
    }
    // A blank search box must not become `?search=`.
    if (query.search?.trim()) {
      params = params.set('search', query.search.trim());
    }
    if (query.limit !== undefined) {
      params = params.set('limit', String(query.limit));
    }
    if (query.offset !== undefined) {
      params = params.set('offset', String(query.offset));
    }
    return this.http.get<DocumentListResponse>(this.projectBase(projectId), {
      params,
    });
  }

  stats(projectId: string): Observable<DocumentStats> {
    return this.http.get<DocumentStats>(`${this.projectBase(projectId)}/stats`);
  }

  upload(
    projectId: string,
    file: File,
    kind: DocumentKind = 'other',
  ): Observable<DocumentDetail> {
    const body = new FormData();
    body.append('file', file, file.name);
    // No Content-Type header is set on purpose: the browser must add the
    // multipart boundary, and setting it by hand drops that silently.
    return this.http.post<DocumentDetail>(this.projectBase(projectId), body, {
      params: new HttpParams().set('kind', kind),
    });
  }

  get(documentId: string): Observable<DocumentDetail> {
    return this.http.get<DocumentDetail>(this.documentBase(documentId));
  }

  pages(
    documentId: string,
    limit = 25,
    offset = 0,
  ): Observable<DocumentPagesResponse> {
    return this.http.get<DocumentPagesResponse>(
      `${this.documentBase(documentId)}/pages`,
      { params: new HttpParams().set('limit', limit).set('offset', offset) },
    );
  }

  /**
   * The original bytes.
   *
   * Fetched through `HttpClient` rather than linked to directly: the file
   * lives outside any web root and the route is authorised, so an `<a href>`
   * would 401. The interceptor attaches the token here.
   */
  download(documentId: string): Observable<Blob> {
    return this.http.get(`${this.documentBase(documentId)}/content`, {
      responseType: 'blob',
    });
  }

  updateKind(
    documentId: string,
    kind: DocumentKind,
  ): Observable<DocumentDetail> {
    return this.http.patch<DocumentDetail>(this.documentBase(documentId), {
      kind,
    });
  }

  remove(documentId: string): Observable<void> {
    return this.http.delete<void>(this.documentBase(documentId));
  }

  reprocess(documentId: string): Observable<ProcessingJob> {
    return this.http.post<ProcessingJob>(
      `${this.documentBase(documentId)}/reprocess`,
      {},
    );
  }
}
