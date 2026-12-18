import { HttpInterceptorFn } from '@angular/common/http';

/**
 * Attaches the bearer token to API calls.
 *
 * Phase 1 has no authentication, so this is deliberately a pass-through: the
 * interceptor chain is wired now so that Phase 2 only has to fill in the token
 * lookup rather than restructure the HTTP stack.
 *
 * The token is only ever attached to same-origin /api URLs — never to a
 * third-party host.
 */
export const authInterceptor: HttpInterceptorFn = (req, next) => {
  if (!req.url.startsWith('/api')) {
    return next(req);
  }

  // Phase 2: const token = inject(AuthService).token();
  const token: string | null = null;
  if (!token) {
    return next(req);
  }

  return next(
    req.clone({ setHeaders: { Authorization: `Bearer ${token}` } }),
  );
};
