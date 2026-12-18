import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { ProjectsApi } from './projects.api';

describe('ProjectsApi', () => {
  let api: ProjectsApi;
  let httpMock: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
      ],
    });
    api = TestBed.inject(ProjectsApi);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => httpMock.verify({ ignoreCancelled: true }));

  it('sends no query parameters for an unfiltered list', () => {
    api.list().subscribe();
    const request = httpMock.expectOne('/api/v1/projects');
    expect(request.request.params.keys()).toEqual([]);
    request.flush({ items: [], total: 0, limit: 50, offset: 0 });
  });

  it('omits a blank search box rather than sending search=', () => {
    api.list({ search: '   ', status: null }).subscribe();
    const request = httpMock.expectOne(
      (r) => r.url === '/api/v1/projects' && !r.params.has('search'),
    );
    request.flush({ items: [], total: 0, limit: 50, offset: 0 });
  });

  it('trims the search term it does send', () => {
    api.list({ search: '  payments ' }).subscribe();
    const request = httpMock.expectOne(
      (r) => r.params.get('search') === 'payments',
    );
    request.flush({ items: [], total: 0, limit: 50, offset: 0 });
  });

  it('passes status and pagination through', () => {
    api.list({ status: 'active', limit: 12, offset: 24 }).subscribe();
    const request = httpMock.expectOne(
      (r) =>
        r.params.get('status') === 'active' &&
        r.params.get('limit') === '12' &&
        r.params.get('offset') === '24',
    );
    request.flush({ items: [], total: 0, limit: 12, offset: 24 });
  });

  it('archives via DELETE on the project URL', () => {
    api.remove('abc').subscribe();
    const request = httpMock.expectOne('/api/v1/projects/abc');
    expect(request.request.method).toBe('DELETE');
    request.flush(null, { status: 204, statusText: 'No Content' });
  });
});
