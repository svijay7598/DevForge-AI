import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import {
  ActivatedRouteSnapshot,
  RouterStateSnapshot,
  UrlTree,
  provideRouter,
} from '@angular/router';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { CurrentUser, TokenResponse } from '@models/auth.models';
import { authGuard, guestGuard } from './auth.guard';

const REFRESH_KEY = 'devforge.refresh_token';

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
  organizations: [],
  active_organization_id: 'org-1',
  permissions: [],
};

const tick = (): Promise<void> =>
  new Promise((resolve) => setTimeout(resolve, 0));

describe('authGuard', () => {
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
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpMock.verify({ ignoreCancelled: true });
    localStorage.clear();
  });

  function run(guard: typeof authGuard, url: string) {
    const route = {} as ActivatedRouteSnapshot;
    const state = { url } as RouterStateSnapshot;
    return TestBed.runInInjectionContext(
      () => guard(route, state) as Promise<boolean | UrlTree>,
    );
  }

  it('sends an anonymous visitor to /login with a returnUrl', async () => {
    const result = await run(authGuard, '/projects/abc');

    expect(result).toBeInstanceOf(UrlTree);
    const tree = result as UrlTree;
    expect(tree.toString()).toContain('/login');
    expect(tree.queryParams['returnUrl']).toBe('/projects/abc');
  });

  it('lets a restorable session through', async () => {
    localStorage.setItem(REFRESH_KEY, 'refresh-0');

    const pending = run(authGuard, '/projects');
    await tick();
    httpMock.expectOne('/api/v1/auth/refresh').flush(TOKENS);
    await tick();
    httpMock.expectOne('/api/v1/auth/me').flush(USER);

    expect(await pending).toBe(true);
  });

  it('blocks when the stored refresh token is no longer valid', async () => {
    localStorage.setItem(REFRESH_KEY, 'stale');

    const pending = run(authGuard, '/projects');
    await tick();
    httpMock
      .expectOne('/api/v1/auth/refresh')
      .flush(
        { title: 'Unauthorized', status: 401, detail: 'Invalid refresh token.' },
        { status: 401, statusText: 'Unauthorized' },
      );

    expect(await pending).toBeInstanceOf(UrlTree);
  });
});

describe('guestGuard', () => {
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
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpMock.verify({ ignoreCancelled: true });
    localStorage.clear();
  });

  function run(url: string) {
    const route = {} as ActivatedRouteSnapshot;
    const state = { url } as RouterStateSnapshot;
    return TestBed.runInInjectionContext(
      () => guestGuard(route, state) as Promise<boolean | UrlTree>,
    );
  }

  it('shows the login screen to an anonymous visitor', async () => {
    expect(await run('/login')).toBe(true);
  });

  it('redirects an already signed-in user to the dashboard', async () => {
    localStorage.setItem(REFRESH_KEY, 'refresh-0');

    const pending = run('/login');
    await tick();
    httpMock.expectOne('/api/v1/auth/refresh').flush(TOKENS);
    await tick();
    httpMock.expectOne('/api/v1/auth/me').flush(USER);

    const result = await pending;
    expect(result).toBeInstanceOf(UrlTree);
    expect((result as UrlTree).toString()).toContain('/dashboard');
  });
});
