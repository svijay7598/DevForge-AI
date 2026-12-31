import { inject } from '@angular/core';
import { CanActivateFn, Router, UrlTree } from '@angular/router';

import { AuthService } from '@core/services/auth.service';

/**
 * Gate for everything behind a login.
 *
 * On a cold start the session is still `unknown`, so the guard awaits
 * `restore()` — which exchanges the persisted refresh token for a live access
 * token — rather than bouncing a user who is in fact signed in.
 *
 * This is a navigation aid, not a security boundary. Every API call is
 * authorised server-side; a user who defeats this guard reaches a screen that
 * can load no data.
 */
export const authGuard: CanActivateFn = async (
  _route,
  state,
): Promise<boolean | UrlTree> => {
  const auth = inject(AuthService);
  const router = inject(Router);

  if (await auth.restore()) {
    return true;
  }

  return router.createUrlTree(['/login'], {
    queryParams: { returnUrl: state.url },
  });
};

/**
 * The inverse: keeps an already-signed-in user off the login and register
 * screens, which would otherwise be a dead end.
 */
export const guestGuard: CanActivateFn = async (): Promise<
  boolean | UrlTree
> => {
  const auth = inject(AuthService);
  const router = inject(Router);

  if (await auth.restore()) {
    return router.createUrlTree(['/dashboard']);
  }
  return true;
};
