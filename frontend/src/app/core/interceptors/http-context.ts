import { HttpContext, HttpContextToken } from '@angular/common/http';

/**
 * Opt out of the automatic error toast for a single request.
 *
 * Needed where a non-2xx status carries meaning the caller renders itself.
 * /readyz is the canonical case: a 503 is not a failure to report, it *is*
 * the answer, and its body is a full readiness report.
 */
export const SKIP_ERROR_TOAST = new HttpContextToken<boolean>(() => false);

export function skipErrorToast(): HttpContext {
  return new HttpContext().set(SKIP_ERROR_TOAST, true);
}
