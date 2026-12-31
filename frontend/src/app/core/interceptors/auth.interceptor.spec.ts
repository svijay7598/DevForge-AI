import { HttpClient, provideHttpClient, withInterceptors } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { AuthService } from '@core/services/auth.service';
import { CurrentUser, TokenResponse } from '@models/auth.models';
import { authInterceptor } from './auth.interceptor';

const REFRESH_KEY = 'devforge.refresh_token';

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
  organizations: [],
  active_organization_id: 'org-1',
  permissions: [],
};

describe('authInterceptor', () => {
  let http: HttpClient;
  let httpMock: HttpTestingController;
  let auth: AuthService;

  beforeEach(() => {
    localStorage.clear();
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideRouter([]),
        provideHttpClient(withInterceptors([authInterceptor])),
        provideHttpClientTesting(),
      ],
    });
    http = TestBed.inject(HttpClient);
    httpMock = TestBed.inject(HttpTestingController);
    auth = TestBed.inject(AuthService);
  });

  afterEach(() => {
    httpMock.verify({ ignoreCancelled: true });
    localStorage.clear();
  });

  async function signIn(): Promise<void> {
    const done = auth.login({ email: 'dev@example.com', password: 'x' });
    await tick();
    httpMock.expectOne('/api/v1/auth/login').flush(TOKENS);
    await tick();
    httpMock.expectOne('/api/v1/auth/me').flush(USER);
    await done;
  }

  it('sends no Authorization header when nobody is signed in', () => {
    http.get('/api/v1/projects').subscribe();
    const request = httpMock.expectOne('/api/v1/projects');
    expect(request.request.headers.has('Authorization')).toBe(false);
    request.flush({});
  });

  it('attaches the bearer token to API requests', async () => {
    await signIn();

    http.get('/api/v1/projects').subscribe();
    const request = httpMock.expectOne('/api/v1/projects');
    expect(request.request.headers.get('Authorization')).toBe('Bearer access-1');
    request.flush({});
  });

  it('never attaches the token to a third-party URL', async () => {
    await signIn();

    http.get('https://example.com/telemetry').subscribe();
    const request = httpMock.expectOne('https://example.com/telemetry');
    expect(request.request.headers.has('Authorization')).toBe(false);
    request.flush({});
  });

  it('refreshes once and retries the original request after a 401', async () => {
    await signIn();

    let body: unknown;
    http.get('/api/v1/projects').subscribe((value) => (body = value));

    httpMock
      .expectOne('/api/v1/projects')
      .flush(
        { title: 'Unauthorized', status: 401, detail: 'Token has expired.' },
        { status: 401, statusText: 'Unauthorized' },
      );

    httpMock.expectOne('/api/v1/auth/refresh').flush({
      ...TOKENS,
      access_token: 'access-2',
      refresh_token: 'refresh-2',
    });

    const retry = httpMock.expectOne('/api/v1/projects');
    expect(retry.request.headers.get('Authorization')).toBe('Bearer access-2');
    retry.flush({ items: [] });

    expect(body).toEqual({ items: [] });
  });

  it('does not try to refresh a 401 from the auth endpoints themselves', async () => {
    await signIn();

    let failed = false;
    http
      .post('/api/v1/auth/login', {})
      .subscribe({ error: () => (failed = true) });

    httpMock
      .expectOne('/api/v1/auth/login')
      .flush(
        { title: 'Unauthorized', status: 401, detail: 'Bad credentials.' },
        { status: 401, statusText: 'Unauthorized' },
      );

    // Retrying here would re-enter the very refresh that is failing.
    httpMock.expectNone('/api/v1/auth/refresh');
    expect(failed).toBe(true);
  });

  it('gives up and surfaces the original error when the refresh fails', async () => {
    await signIn();

    let status = 0;
    http
      .get('/api/v1/projects')
      .subscribe({ error: (error: { status: number }) => (status = error.status) });

    httpMock
      .expectOne('/api/v1/projects')
      .flush(
        { title: 'Unauthorized', status: 401, detail: 'Token has expired.' },
        { status: 401, statusText: 'Unauthorized' },
      );
    httpMock
      .expectOne('/api/v1/auth/refresh')
      .flush(
        { title: 'Unauthorized', status: 401, detail: 'Invalid refresh token.' },
        { status: 401, statusText: 'Unauthorized' },
      );

    expect(status).toBe(401);
    expect(localStorage.getItem(REFRESH_KEY)).toBeNull();
  });

  it('leaves a 403 alone — that is an authorisation answer, not an expiry', async () => {
    await signIn();

    let status = 0;
    http
      .get('/api/v1/projects')
      .subscribe({ error: (error: { status: number }) => (status = error.status) });

    httpMock
      .expectOne('/api/v1/projects')
      .flush(
        { title: 'Forbidden', status: 403, detail: 'Not allowed.' },
        { status: 403, statusText: 'Forbidden' },
      );

    httpMock.expectNone('/api/v1/auth/refresh');
    expect(status).toBe(403);
  });
});
