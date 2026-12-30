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
import { RAG_INSPECT } from '@models/diagnostics.models';
import { requirePermission } from './permission.guard';

const REFRESH_KEY = 'devforge.refresh_token';

const TOKENS: TokenResponse = {
  access_token: 'access-1',
  refresh_token: 'refresh-1',
  token_type: 'bearer',
  expires_at: '2030-01-01T00:00:00Z',
};

function userWith(permissions: readonly string[]): CurrentUser {
  return {
    id: 'user-1',
    email: 'owner@example.com',
    full_name: 'Owner Example',
    is_active: true,
    last_login_at: null,
    created_at: '2026-01-01T00:00:00Z',
    organizations: [],
    active_organization_id: 'org-1',
    permissions,
  };
}

const tick = (): Promise<void> =>
  new Promise((resolve) => setTimeout(resolve, 0));

describe('requirePermission', () => {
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
      () =>
        requirePermission(RAG_INSPECT)(route, state) as Promise<
          boolean | UrlTree
        >,
    );
  }

  async function restoreAs(permissions: readonly string[]) {
    localStorage.setItem(REFRESH_KEY, 'refresh-0');
    const pending = run('/rag-pipeline');
    await tick();
    httpMock.expectOne('/api/v1/auth/refresh').flush(TOKENS);
    await tick();
    httpMock.expectOne('/api/v1/auth/me').flush(userWith(permissions));
    return pending;
  }

  it('lets a user holding the permission through', async () => {
    expect(await restoreAs([RAG_INSPECT])).toBe(true);
  });

  it('redirects a signed-in user who lacks it', async () => {
    const result = await restoreAs(['rag:read', 'rag:query']);

    expect(result).toBeInstanceOf(UrlTree);
    // Back to the dashboard, not to a "forbidden" page: a dedicated denial
    // screen would tell them the page exists.
    expect((result as UrlTree).toString()).toContain('/dashboard');
  });

  it('sends an anonymous visitor to login with a returnUrl', async () => {
    const result = await run('/rag-pipeline');

    expect(result).toBeInstanceOf(UrlTree);
    const tree = result as UrlTree;
    expect(tree.toString()).toContain('/login');
    expect(tree.queryParams['returnUrl']).toBe('/rag-pipeline');
  });

  it('waits for the session to restore before deciding', async () => {
    /**
     * The failure this prevents: on a cold start the profile has not been
     * fetched, so an un-awaited permission check sees an empty list and
     * refuses an owner who is in fact signed in.
     */
    expect(await restoreAs([RAG_INSPECT])).toBe(true);
  });
});
