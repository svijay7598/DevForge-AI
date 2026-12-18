import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { CurrentUser, TokenResponse } from '@models/auth.models';
import { AuthService } from './auth.service';

const REFRESH_KEY = 'devforge.refresh_token';

/**
 * Let pending promise callbacks run.
 *
 * The service awaits each call before issuing the next, so a flush and the
 * request it unblocks are separated by at least one microtask. Without this
 * the spec would expect a request that has not been made yet.
 */
const tick = (): Promise<void> =>
  new Promise((resolve) => setTimeout(resolve, 0));

const TOKENS: TokenResponse = {
  access_token: 'access-1',
  refresh_token: 'refresh-1',
  token_type: 'bearer',
  expires_at: '2030-01-01T00:00:00Z',
};

const USER: CurrentUser = {
  id: 'user-1',
  email: 'dev@example.com',
  full_name: 'Dev Example',
  is_active: true,
  last_login_at: null,
  created_at: '2026-01-01T00:00:00Z',
  organizations: [
    { id: 'org-1', name: 'Acme', slug: 'acme', role: 'owner' },
  ],
  active_organization_id: 'org-1',
  permissions: ['project:read', 'project:create'],
};

describe('AuthService', () => {
  let service: AuthService;
  let httpMock: HttpTestingController;

  beforeEach(() => {
    localStorage.clear();
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
      ],
    });
    service = TestBed.inject(AuthService);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpMock.verify({ ignoreCancelled: true });
    localStorage.clear();
  });

  async function completeLogin(): Promise<void> {
    const done = service.login({ email: 'dev@example.com', password: 'x' });
    await tick();
    httpMock.expectOne('/api/v1/auth/login').flush(TOKENS);
    await tick();
    httpMock.expectOne('/api/v1/auth/me').flush(USER);
    await done;
  }

  it('starts in the unknown state so a guard knows to restore', () => {
    expect(service.status()).toBe('unknown');
    expect(service.isAuthenticated()).toBe(false);
  });

  it('holds the access token in memory and never writes it to storage', async () => {
    await completeLogin();

    expect(service.token()).toBe('access-1');
    // The whole of localStorage is searched, not just the known key: the
    // point is that the access token is nowhere on disk at all.
    const stored = Object.keys(localStorage).map((k) => localStorage.getItem(k));
    expect(stored).not.toContain('access-1');
    expect(localStorage.getItem(REFRESH_KEY)).toBe('refresh-1');
  });

  it('exposes the signed-in user and their active organization', async () => {
    await completeLogin();

    expect(service.status()).toBe('authenticated');
    expect(service.user()?.email).toBe('dev@example.com');
    expect(service.activeOrganization()?.name).toBe('Acme');
  });

  it('answers permission questions from what the server granted', async () => {
    await completeLogin();

    expect(service.can('project:create')).toBe(true);
    expect(service.can('project:delete')).toBe(false);
  });

  it('restores a session from the persisted refresh token', async () => {
    localStorage.setItem(REFRESH_KEY, 'refresh-0');

    const restored = service.restore();
    await tick();
    httpMock.expectOne('/api/v1/auth/refresh').flush(TOKENS);
    await tick();
    httpMock.expectOne('/api/v1/auth/me').flush(USER);

    expect(await restored).toBe(true);
    expect(service.token()).toBe('access-1');
  });

  it('does not call the API at all when there is no refresh token', async () => {
    expect(await service.restore()).toBe(false);
    expect(service.status()).toBe('anonymous');
    httpMock.expectNone('/api/v1/auth/refresh');
  });

  it('clears the session when the refresh token is rejected', async () => {
    localStorage.setItem(REFRESH_KEY, 'stale');

    const restored = service.restore();
    await tick();
    httpMock
      .expectOne('/api/v1/auth/refresh')
      .flush(
        { title: 'Unauthorized', status: 401, detail: 'Invalid refresh token.' },
        { status: 401, statusText: 'Unauthorized' },
      );

    expect(await restored).toBe(false);
    expect(service.status()).toBe('anonymous');
    // A rejected refresh token must not be left behind to be retried forever.
    expect(localStorage.getItem(REFRESH_KEY)).toBeNull();
  });

  it('issues one refresh call no matter how many callers ask at once', async () => {
    localStorage.setItem(REFRESH_KEY, 'refresh-0');

    const first = service.refreshAccessToken();
    const second = service.refreshAccessToken();
    const results = Promise.all([
      new Promise<string>((resolve) => first.subscribe(resolve)),
      new Promise<string>((resolve) => second.subscribe(resolve)),
    ]);

    // expectOne fails if the service fired two refreshes.
    httpMock.expectOne('/api/v1/auth/refresh').flush(TOKENS);

    expect(await results).toEqual(['access-1', 'access-1']);
  });

  it('revokes the refresh token server-side on logout', async () => {
    await completeLogin();

    const done = service.logout({ redirect: false });
    await tick();
    const request = httpMock.expectOne('/api/v1/auth/logout');
    expect(request.request.body).toEqual({ refresh_token: 'refresh-1' });
    request.flush(null, { status: 204, statusText: 'No Content' });
    await done;

    expect(service.status()).toBe('anonymous');
    expect(service.token()).toBeNull();
    expect(localStorage.getItem(REFRESH_KEY)).toBeNull();
  });

  it('still ends the local session when the logout call fails', async () => {
    await completeLogin();

    const done = service.logout({ redirect: false });
    await tick();
    httpMock
      .expectOne('/api/v1/auth/logout')
      .error(new ProgressEvent('error'), { status: 500 });
    await done;

    // A failing server must not trap the user in a logged-in UI.
    expect(service.status()).toBe('anonymous');
    expect(localStorage.getItem(REFRESH_KEY)).toBeNull();
  });
});
