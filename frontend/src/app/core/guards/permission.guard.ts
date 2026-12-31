import { inject } from '@angular/core';
import { CanActivateFn, Router, UrlTree } from '@angular/router';

import { AuthService } from '@core/services/auth.service';

/**
 * Keeps a signed-in user off a page their role cannot use.
 *
 * Like `authGuard`, this is a navigation aid and not a security boundary.
 * The server re-checks the permission on every request, so a user who
 * defeats this guard reaches a page whose every call returns 403. What it
 * buys is that nobody is shown a screen that can only fail.
 *
 * `restore()` is awaited first for the same reason `authGuard` does it: on a
 * cold start the profile — and with it the permission list — has not been
 * fetched yet, and an un-awaited check would refuse everybody.
 */
export function requirePermission(permission: string): CanActivateFn {
  return async (_route, state): Promise<boolean | UrlTree> => {
    const auth = inject(AuthService);
    const router = inject(Router);

    if (!(await auth.restore())) {
      return router.createUrlTree(['/login'], {
        queryParams: { returnUrl: state.url },
      });
    }

    if (auth.can(permission)) {
      return true;
    }

    // Back to the dashboard rather than to a "forbidden" screen. The page
    // is hidden from this user entirely, and a dedicated denial page would
    // tell them it exists.
    return router.createUrlTree(['/dashboard']);
  };
}
