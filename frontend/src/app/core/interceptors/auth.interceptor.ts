import {
  HttpErrorResponse,
  HttpInterceptorFn,
  HttpRequest,
} from '@angular/common/http';
import { inject } from '@angular/core';
import { catchError, switchMap, throwError } from 'rxjs';

import { AuthService } from '@core/services/auth.service';

/** Endpoints that mint or rotate tokens; never retried with a refresh. */
const AUTH_ENDPOINT = '/api/v1/auth/';

function withToken(req: HttpRequest<unknown>, token: string) {
  return req.clone({ setHeaders: { Authorization: `Bearer ${token}` } });
}

/**
 * Attaches the bearer token, and transparently recovers from one expiry.
 *
 * Two rules keep this from misbehaving:
 *
 * 1. The token goes only on same-origin `/api` URLs. A request to a third
 *    party must never carry our credentials.
 * 2. A 401 from `/api/v1/auth/*` is never retried. Those endpoints are how a
 *    refresh happens, so retrying one would re-enter the refresh that is
 *    already failing. `AuthService.refreshAccessToken` is single-flight, so
 *    N requests failing at once cause exactly one refresh call.
 */
export const authInterceptor: HttpInterceptorFn = (req, next) => {
  if (!req.url.startsWith('/api')) {
    return next(req);
  }

  const auth = inject(AuthService);
  const token = auth.token();
  const outgoing = token ? withToken(req, token) : req;

  return next(outgoing).pipe(
    catchError((error: unknown) => {
      const isUnauthorized =
        error instanceof HttpErrorResponse && error.status === 401;
      const isRetryable =
        isUnauthorized &&
        !req.url.includes(AUTH_ENDPOINT) &&
        auth.hasRefreshToken();

      if (!isRetryable) {
        return throwError(() => error);
      }

      return auth.refreshAccessToken().pipe(
        switchMap((fresh) => next(withToken(req, fresh))),
        catchError(() => throwError(() => error)),
      );
    }),
  );
};
