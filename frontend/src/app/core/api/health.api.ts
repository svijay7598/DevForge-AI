import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, catchError, throwError } from 'rxjs';

import { environment } from '@env/environment';
import { LivenessResponse, ReadinessResponse } from '@models/health.models';
import { skipErrorToast } from '../interceptors/http-context';

/**
 * Typed façade over the health endpoints.
 *
 * Project rule: feature components never inject HttpClient directly. They go
 * through an API service like this one, so URLs, headers and response types
 * live in exactly one place per resource.
 */
@Injectable({ providedIn: 'root' })
export class HealthApi {
  private readonly http = inject(HttpClient);
  private readonly base = environment.apiBaseUrl;

  liveness(): Observable<LivenessResponse> {
    return this.http.get<LivenessResponse>(`${this.base}/healthz`);
  }

  /**
   * A 503 from /readyz is an expected, meaningful answer — one dependency is
   * down and the body says which. It is unwrapped back into a normal result
   * so the dashboard renders a degraded state instead of an error.
   */
  readiness(): Observable<ReadinessResponse> {
    return this.http
      .get<ReadinessResponse>(`${this.base}/readyz`, {
        context: skipErrorToast(),
      })
      .pipe(
        catchError((error: HttpErrorResponse) => {
          const body: unknown = error.error;
          if (error.status === 503 && isReadinessResponse(body)) {
            return [body];
          }
          return throwError(() => error);
        }),
      );
  }
}

function isReadinessResponse(body: unknown): body is ReadinessResponse {
  return (
    typeof body === 'object' &&
    body !== null &&
    'ready' in body &&
    'components' in body
  );
}
