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
import { DocumentDetail, PaginationFidelity } from '@models/document.models';
import { DocumentDetailComponent } from './document-detail.component';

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
    return null;
  }
}

const tick = (): Promise<void> =>
  new Promise((resolve) => setTimeout(resolve, 0));

function detail(overrides: Partial<DocumentDetail> = {}): DocumentDetail {
  return {
    id: 'd1',
    project_id: 'p1',
    organization_id: 'org-1',
    filename: 'payments-srs.pdf',
    content_type: 'application/pdf',
    kind: 'srs',
    status: 'ready',
    indexing_status: 'indexed',
    indexing_stalled: false,
    size_bytes: 2048,
    checksum: 'a'.repeat(64),
    page_count: 2,
    character_count: 120,
    pagination_fidelity: 'exact',
    has_text_layer: true,
    error_message: null,
    uploaded_by_id: 'user-1',
    processed_at: '2026-01-01T00:00:05Z',
    doc_metadata: { title: 'Payments SRS' },
    jobs: [
      {
        id: 'j1',
        status: 'succeeded',
        attempt: 1,
        error_message: null,
        started_at: '2026-01-01T00:00:01Z',
        finished_at: '2026-01-01T00:00:05Z',
        created_at: '2026-01-01T00:00:00Z',
      },
    ],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:05Z',
    ...overrides,
  };
}

describe('DocumentDetailComponent', () => {
  let fixture: ComponentFixture<DocumentDetailComponent>;
  let httpMock: HttpTestingController;
  let auth: FakeAuthService;

  beforeEach(() => {
    auth = new FakeAuthService();
    TestBed.configureTestingModule({
      imports: [DocumentDetailComponent],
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
    document: DocumentDetail,
    pages: readonly { page_number: number; text: string }[] = [],
    fidelity: PaginationFidelity | null = document.pagination_fidelity,
  ): Promise<HTMLElement> {
    fixture = TestBed.createComponent(DocumentDetailComponent);
    fixture.componentRef.setInput('id', 'd1');
    await fixture.whenStable();

    httpMock.expectOne('/api/v1/documents/d1').flush(document);
    httpMock
      .expectOne((r) => r.url === '/api/v1/documents/d1/pages')
      .flush({
        document_id: 'd1',
        pagination_fidelity: fidelity,
        total_pages: pages.length,
        items: pages.map((p) => ({ ...p, character_count: p.text.length })),
        limit: 25,
        offset: 0,
      });

    await tick();
    await fixture.whenStable();
    return fixture.nativeElement as HTMLElement;
  }

  it('reads its id from the bound route input, not the constructor', async () => {
    const element = await render(detail());
    expect(element.textContent).toContain('payments-srs.pdf');
  });

  it('labels exact pages plainly', async () => {
    const element = await render(detail(), [
      { page_number: 1, text: 'The system shall...' },
    ]);
    expect(element.textContent).toContain('Page 1');
    expect(element.textContent).toContain(
      'Page numbers match the pages in a viewer',
    );
  });

  it('qualifies an approximate page number in the page header too', async () => {
    const element = await render(
      detail({ pagination_fidelity: 'approximate' }),
      [{ page_number: 1, text: 'Requirement block' }],
      'approximate',
    );
    expect(element.textContent).toContain('Page ~1');
    expect(element.textContent).toContain('explicit page breaks');
  });

  it('explains a blank page rather than rendering an empty box', async () => {
    // Blank pages are kept so numbering does not shift. The UI has to say
    // why there is nothing there.
    const element = await render(detail(), [
      { page_number: 1, text: 'First' },
      { page_number: 2, text: '   ' },
    ]);
    expect(element.textContent).toContain('numbering of');
  });

  it('surfaces an extraction failure with the reason', async () => {
    const element = await render(
      detail({
        status: 'failed',
        error_message: 'This PDF is password-protected.',
        page_count: null,
      }),
    );
    expect(element.textContent).toContain('Extraction failed');
    expect(element.textContent).toContain('password-protected');
  });

  it('distinguishes a scan from a failure', async () => {
    const element = await render(
      detail({
        has_text_layer: false,
        error_message: 'No selectable text was found.',
      }),
    );
    expect(element.textContent).toContain('No selectable text');
    expect(element.textContent).not.toContain('Extraction failed');
  });

  it('offers a retry only for a failed document, and only to an uploader', async () => {
    auth.grant('document:upload');
    const element = await render(
      detail({ status: 'failed', error_message: 'Corrupt file.' }),
    );
    expect(element.textContent).toContain('Retry extraction');
  });

  it('offers indexing for a document that extracted but was never indexed', async () => {
    // The bug this replaces: the control was drawn only for status
    // 'failed', so a stranded READY document -- the common case -- showed no
    // way out at all.
    auth.grant('document:upload');
    const element = await render(
      detail({ status: 'ready', indexing_status: 'pending', indexing_stalled: true }),
    );
    expect(element.textContent).toContain('Index this document');
  });

  it('does not call it a retry when extraction never failed', async () => {
    auth.grant('document:upload');
    const element = await render(
      detail({ status: 'ready', indexing_status: 'pending', indexing_stalled: true }),
    );
    expect(element.textContent).not.toContain('Retry extraction');
  });

  it('offers nothing for a healthy indexed document', async () => {
    auth.grant('document:upload');
    const element = await render(detail());
    expect(element.textContent).not.toContain('Index this document');
    expect(element.textContent).not.toContain('Retry extraction');
  });

  it('says plainly when an extracted document is not searchable', async () => {
    const element = await render(
      detail({ status: 'ready', indexing_status: 'pending', indexing_stalled: true }),
    );
    expect(element.textContent).toContain('Searchable');
    expect(element.textContent).toContain('not indexed');
    expect(element.textContent).toContain('will not start on its own');
  });

  it('reports a healthy document as indexed without the warning', async () => {
    const element = await render(detail());
    expect(element.textContent).toContain('indexed');
    expect(element.textContent).not.toContain('will not start on its own');
  });

  it('hides delete from someone without the permission', async () => {
    const element = await render(detail());
    expect(element.textContent).not.toContain('Delete');
  });

  it('shows the processing history so a failure is traceable', async () => {
    const element = await render(detail());
    expect(element.textContent).toContain('Processing history');
    expect(element.textContent).toContain('succeeded');
  });
});
