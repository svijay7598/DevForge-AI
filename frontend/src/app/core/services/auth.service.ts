import { Injectable, computed, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import {
  Observable,
  catchError,
  finalize,
  firstValueFrom,
  map,
  of,
  shareReplay,
  tap,
  throwError,
} from 'rxjs';

import { AuthApi } from '@core/api/auth.api';
import {
  CurrentUser,
  LoginRequest,
  OrganizationSummary,
  RegisterRequest,
  TokenResponse,
} from '@models/auth.models';

export type AuthState = 'unknown' | 'authenticated' | 'anonymous';

/**
 * Where the refresh token lives between page loads.
 *
 * Storage choice, stated plainly: the **access token is held in memory only**
 * and never written to disk, so it cannot be read back out of storage by
 * anything that outlives the tab. The **refresh token is persisted**, because
 * without it every reload would log the user out.
 *
 * That still leaves the refresh token readable by script, which is the known
 * limitation of any token-based SPA without a server-side session. The
 * mitigations that make it tolerable are on the server and already in place:
 * refresh tokens are stored only as SHA-256 hashes, every use rotates them,
 * and replaying a used one revokes the entire family. A stolen refresh token
 * is therefore single-use and self-reporting rather than a standing key.
 *
 * The real fix is an httpOnly, SameSite cookie issued by a backend-for-
 * frontend. That is a deployment-topology change, noted here so the trade-off
 * is a decision on record rather than an oversight.
 */
const REFRESH_TOKEN_KEY = 'devforge.refresh_token';

@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly api = inject(AuthApi);
  private readonly router = inject(Router);

  /** Access token: memory only, deliberately. */
  private readonly accessToken = signal<string | null>(null);
  private readonly currentUser = signal<CurrentUser | null>(null);
  private readonly state = signal<AuthState>('unknown');

  /** One refresh at a time, shared by every caller that asks while it runs. */
  private refreshInFlight: Observable<string> | null = null;

  readonly user = this.currentUser.asReadonly();
  readonly status = this.state.asReadonly();
  readonly isAuthenticated = computed(() => this.state() === 'authenticated');

  private readonly permissionSet = computed(
    () => new Set(this.currentUser()?.permissions ?? []),
  );

  readonly activeOrganization = computed<OrganizationSummary | null>(() => {
    const user = this.currentUser();
    if (!user?.active_organization_id) {
      return null;
    }
    return (
      user.organizations.find((o) => o.id === user.active_organization_id) ??
      null
    );
  });

  /** Read by the HTTP interceptor. */
  token(): string | null {
    return this.accessToken();
  }

  hasRefreshToken(): boolean {
    return this.readRefreshToken() !== null;
  }

  /**
   * Does the server say this user may do this?
   *
   * For rendering only. The API re-checks every request, so a wrong answer
   * here is a cosmetic bug, never a security hole.
   */
  can(permission: string): boolean {
    return this.permissionSet().has(permission);
  }

  // ----------------------------------------------------------- session entry
  async login(payload: LoginRequest): Promise<void> {
    const tokens = await firstValueFrom(this.api.login(payload));
    this.acceptTokens(tokens);
    await this.loadUser();
  }

  async register(payload: RegisterRequest): Promise<void> {
    const tokens = await firstValueFrom(this.api.register(payload));
    this.acceptTokens(tokens);
    await this.loadUser();
  }

  /**
   * Rebuild the session on a cold start, using the persisted refresh token.
   *
   * Resolves to whether the user ended up authenticated. Safe to call more
   * than once: after the first call the state is no longer `unknown`.
   */
  async restore(): Promise<boolean> {
    if (this.state() !== 'unknown') {
      return this.isAuthenticated();
    }
    if (!this.readRefreshToken()) {
      this.state.set('anonymous');
      return false;
    }
    try {
      await firstValueFrom(this.refreshAccessToken());
      await this.loadUser();
      return true;
    } catch {
      this.clearSession();
      return false;
    }
  }

  /**
   * Rotate the refresh token and adopt the new access token.
   *
   * Deliberately does *not* fetch the current user: the interceptor calls
   * this while retrying a failed request, and a nested /auth/me call that
   * could itself 401 would re-enter this method.
   */
  refreshAccessToken(): Observable<string> {
    if (this.refreshInFlight) {
      return this.refreshInFlight;
    }
    const stored = this.readRefreshToken();
    if (!stored) {
      this.clearSession();
      return throwError(() => new Error('No refresh token is stored.'));
    }

    this.refreshInFlight = this.api.refresh(stored).pipe(
      tap((tokens) => this.acceptTokens(tokens)),
      map((tokens) => tokens.access_token),
      catchError((error: unknown) => {
        // The refresh token is spent, revoked or expired. Either way this
        // session is over; keeping it would loop on every request.
        this.clearSession();
        return throwError(() => error);
      }),
      finalize(() => {
        this.refreshInFlight = null;
      }),
      shareReplay({ bufferSize: 1, refCount: false }),
    );
    return this.refreshInFlight;
  }

  // ------------------------------------------------------------ session exit
  async logout(options: { readonly redirect?: boolean } = {}): Promise<void> {
    const stored = this.readRefreshToken();
    if (stored) {
      // Best effort: a failure here must not trap the user in a logged-in UI.
      await firstValueFrom(
        this.api.logout(stored).pipe(catchError(() => of(void 0))),
      );
    }
    this.clearSession();
    if (options.redirect !== false) {
      await this.router.navigate(['/login']);
    }
  }

  /** Drop every trace of the session without calling the server. */
  clearSession(): void {
    this.accessToken.set(null);
    this.currentUser.set(null);
    this.state.set('anonymous');
    this.writeRefreshToken(null);
  }

  // ---------------------------------------------------------------- internals
  private async loadUser(): Promise<void> {
    const user = await firstValueFrom(this.api.me());
    this.currentUser.set(user);
    this.state.set('authenticated');
  }

  private acceptTokens(tokens: TokenResponse): void {
    this.accessToken.set(tokens.access_token);
    this.writeRefreshToken(tokens.refresh_token);
  }

  private readRefreshToken(): string | null {
    try {
      return localStorage.getItem(REFRESH_TOKEN_KEY);
    } catch {
      // Private browsing modes and blocked third-party storage both throw.
      return null;
    }
  }

  private writeRefreshToken(value: string | null): void {
    try {
      if (value === null) {
        localStorage.removeItem(REFRESH_TOKEN_KEY);
      } else {
        localStorage.setItem(REFRESH_TOKEN_KEY, value);
      }
    } catch {
      // Non-fatal: the session simply will not survive a reload.
    }
  }
}
