import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { catchError, throwError } from 'rxjs';

import { ProblemDetail } from '@models/health.models';
import { NotificationService } from '../services/notification.service';
import { SKIP_ERROR_TOAST } from './http-context';

function isProblemDetail(body: unknown): body is ProblemDetail {
  return (
    typeof body === 'object' &&
    body !== null &&
    'title' in body &&
    'status' in body
  );
}

/**
 * Translates the API's RFC 7807 problem+json into a user-facing toast.
 *
 * The backend guarantees this shape for every error (see
 * backend/app/core/exceptions.py), so this is the only place in the app that
 * needs to understand HTTP failure. Callers that render a non-2xx themselves
 * opt out with `skipErrorToast()`.
 */
export const errorInterceptor: HttpInterceptorFn = (req, next) => {
  const notifications = inject(NotificationService);

  return next(req).pipe(
    catchError((error: HttpErrorResponse) => {
      if (req.context.get(SKIP_ERROR_TOAST)) {
        return throwError(() => error);
      }

      // status 0 means the request never reached the server at all.
      if (error.status === 0) {
        notifications.error(
          'Cannot reach the DevForge API. Check that the backend is running.',
        );
        return throwError(() => error);
      }

      const body: unknown = error.error;
      if (isProblemDetail(body)) {
        notifications.error(body.detail || body.title, body.correlation_id);
      } else {
        notifications.error(`Request failed with status ${error.status}.`);
      }

      return throwError(() => error);
    }),
  );
};
