import { HttpErrorResponse } from '@angular/common/http';

import { ProblemDetail } from '@models/health.models';

export function isProblemDetail(body: unknown): body is ProblemDetail {
  return (
    typeof body === 'object' &&
    body !== null &&
    'title' in body &&
    'status' in body
  );
}

/**
 * The message to show a user for a failed request.
 *
 * The API returns RFC 7807 for every error, so `detail` is a sentence written
 * for a human. Anything else came from the network stack rather than the
 * application, and gets a generic message — a raw stack or URL in the UI
 * helps nobody and can leak internals.
 */
export function problemMessage(error: unknown, fallback: string): string {
  if (error instanceof HttpErrorResponse) {
    if (error.status === 0) {
      return 'Could not reach the server. Check your connection and try again.';
    }
    if (isProblemDetail(error.error) && error.error.detail) {
      return error.error.detail;
    }
  }
  return fallback;
}

/** The correlation id to quote in a bug report, when the API supplied one. */
export function problemCorrelationId(error: unknown): string | undefined {
  if (error instanceof HttpErrorResponse && isProblemDetail(error.error)) {
    return error.error.correlation_id;
  }
  return undefined;
}
