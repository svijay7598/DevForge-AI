import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { AuthService } from '@core/services/auth.service';
import { DocumentSummary } from '@models/document.models';
import { DocumentListComponent } from './document-list.component';

class FakeAuthService {
  private granted = new Set<string>();
  readonly user = () => null;
  readonly activeOrganization = () => null;
  grant(...permissions: string[]): void {
    this.granted = new Set(permissions);
  }
  can(permission: string): boolean {
    return this.granted.has(permission);
  }
  token(): string | null {
    // No token, so the SSE service returns a no-op and these specs never
    // open a real EventSource.
    return null;
  }
}

const tick = (): Promise<void> =>
  new Promise((resolve) => setTimeout(resolve, 0));

function summary(overrides: Partial<DocumentSummary> = {}): DocumentSummary {
  return {
    id: 'd1',
    project_id: 'p1',
    filename: 'payments-srs.pdf',
    content_type: 'application/pdf',
    kind: 'srs',
    status: 'ready',
    indexing_status: 'indexed',
    indexing_stalled: false,
    size_bytes: 2048,
    page_count: 12,
    pagination_fidelity: 'exact',
    has_text_layer: true,
    error_message: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

const EMPTY_STATS = {
  total_documents: 0,
  pending: 0,
  processing: 0,
  ready: 0,
  failed: 0,
};

describe('DocumentListComponent', () => {
  let fixture: ComponentFixture<DocumentListComponent>;
  let httpMock: HttpTestingController;
  let auth: FakeAuthService;

  beforeEach(() => {
    auth = new FakeAuthService();
    TestBed.configureTestingModule({
      imports: [DocumentListComponent],
      providers: [
        provideZonelessChangeDetection(),
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: AuthService, useValue: auth },
      ],
    });
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => httpMock.verify({ ignoreCancelled: true }));

  async function render(
    documents: readonly DocumentSummary[],
    stats = EMPTY_STATS,
  ): Promise<HTMLElement> {
    fixture = TestBed.createComponent(DocumentListComponent);
    fixture.componentRef.setInput('id', 'p1');
    await fixture.whenStable();

    httpMock
      .expectOne((r) => r.url === '/api/v1/projects/p1/documents')
      .flush({
        items: documents,
        total: documents.length,
        limit: 25,
        offset: 0,
      });
    httpMock
      .expectOne('/api/v1/projects/p1/documents/stats')
      .flush({ ...stats, total_documents: documents.length });

    await tick();
    await fixture.whenStable();
    return fixture.nativeElement as HTMLElement;
  }

  it('loads the project it was given rather than reading the route itself', async () => {
    // Route inputs bind after construction, so the request must come from
    // an effect. If it came from the constructor the id would be undefined.
    const element = await render([summary()]);
    expect(element.textContent).toContain('payments-srs.pdf');
  });

  it('renders an exact page count plainly', async () => {
    const element = await render([summary({ page_count: 12 })]);
    expect(element.textContent).toContain('12 pages');
  });

  it('marks an approximate page count so the hedge is visible', async () => {
    const element = await render([
      summary({ pagination_fidelity: 'approximate', page_count: 4 }),
    ]);
    expect(element.textContent).toContain('~4 pages');
  });

  it('calls a paperless document sections rather than pages', async () => {
    const element = await render([
      summary({ pagination_fidelity: 'none', page_count: 1 }),
    ]);
    expect(element.textContent).toContain('1 section');
  });

  it('shows no page count at all while extraction has not run', async () => {
    const element = await render([
      summary({ status: 'pending', page_count: null, pagination_fidelity: null }),
    ]);
    expect(element.textContent).not.toContain('0 pages');
  });

  it('hides the upload control from someone who cannot upload', async () => {
    const element = await render([summary()]);
    expect(element.querySelector('.dropzone')).toBeNull();
  });

  it('shows the upload control to someone who can', async () => {
    auth.grant('document:upload');
    const element = await render([summary()]);
    expect(element.querySelector('.dropzone')).not.toBeNull();
  });

  it('shows the classification that will actually be sent', async () => {
    // A select whose rendered selection disagrees with the value the
    // component will upload is a lie the user has no way to notice.
    auth.grant('document:upload');
    const element = await render([summary()]);
    const select = element.querySelector<HTMLSelectElement>('#kind');
    expect(select?.value).toBe('other');
  });

  it('explains an empty project instead of showing a bare table', async () => {
    const element = await render([]);
    expect(element.textContent).toContain('No documents yet');
  });
});
