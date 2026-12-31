import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { DocumentsApi } from './documents.api';

describe('DocumentsApi', () => {
  let api: DocumentsApi;
  let httpMock: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
      ],
    });
    api = TestBed.inject(DocumentsApi);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => httpMock.verify({ ignoreCancelled: true }));

  it('lists documents under their project', () => {
    api.list('p1').subscribe();
    const request = httpMock.expectOne(
      (r) => r.url === '/api/v1/projects/p1/documents',
    );
    expect(request.request.params.keys()).toEqual([]);
    request.flush({ items: [], total: 0, limit: 25, offset: 0 });
  });

  it('omits a blank search box rather than sending search=', () => {
    api.list('p1', { search: '  ', status: null }).subscribe();
    const request = httpMock.expectOne(
      (r) =>
        r.url === '/api/v1/projects/p1/documents' && !r.params.has('search'),
    );
    request.flush({ items: [], total: 0, limit: 25, offset: 0 });
  });

  it('passes status and kind filters through', () => {
    api.list('p1', { status: 'failed', kind: 'srs' }).subscribe();
    const request = httpMock.expectOne(
      (r) => r.url === '/api/v1/projects/p1/documents',
    );
    expect(request.request.params.get('status')).toBe('failed');
    expect(request.request.params.get('kind')).toBe('srs');
    request.flush({ items: [], total: 0, limit: 25, offset: 0 });
  });

  it('uploads as multipart and lets the browser set the boundary', () => {
    const file = new File(['# Spec'], 'spec.md', { type: 'text/markdown' });
    api.upload('p1', file, 'srs').subscribe();

    const request = httpMock.expectOne(
      (r) => r.url === '/api/v1/projects/p1/documents',
    );
    expect(request.request.method).toBe('POST');
    expect(request.request.body).toBeInstanceOf(FormData);
    expect(request.request.params.get('kind')).toBe('srs');
    // Setting Content-Type by hand would drop the multipart boundary.
    expect(request.request.headers.has('Content-Type')).toBe(false);
    request.flush({});
  });

  it('addresses a document by id, not through its project', () => {
    api.get('d1').subscribe();
    httpMock.expectOne('/api/v1/documents/d1').flush({});
  });

  it('requests page windows with explicit limit and offset', () => {
    api.pages('d1', 10, 20).subscribe();
    const request = httpMock.expectOne(
      (r) => r.url === '/api/v1/documents/d1/pages',
    );
    expect(request.request.params.get('limit')).toBe('10');
    expect(request.request.params.get('offset')).toBe('20');
    request.flush({
      document_id: 'd1',
      pagination_fidelity: 'exact',
      total_pages: 0,
      items: [],
      limit: 10,
      offset: 20,
    });
  });

  it('downloads content as a blob through HttpClient', () => {
    // Not an <a href>: the route is authorised, so the token has to be
    // attached by the interceptor.
    api.download('d1').subscribe();
    const request = httpMock.expectOne('/api/v1/documents/d1/content');
    expect(request.request.responseType).toBe('blob');
    request.flush(new Blob(['x']));
  });

  it('sends only the kind when reclassifying', () => {
    api.updateKind('d1', 'brd').subscribe();
    const request = httpMock.expectOne('/api/v1/documents/d1');
    expect(request.request.method).toBe('PATCH');
    expect(request.request.body).toEqual({ kind: 'brd' });
    request.flush({});
  });

  it('posts to reprocess', () => {
    api.reprocess('d1').subscribe();
    const request = httpMock.expectOne('/api/v1/documents/d1/reprocess');
    expect(request.request.method).toBe('POST');
    request.flush({});
  });

  it('deletes by document id', () => {
    api.remove('d1').subscribe();
    const request = httpMock.expectOne('/api/v1/documents/d1');
    expect(request.request.method).toBe('DELETE');
    request.flush(null);
  });
});
