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
import { ProjectListResponse } from '@models/project.models';
import { ProjectListComponent } from './project-list.component';

/** Stands in for a signed-in user with a chosen permission set. */
class FakeAuthService {
  private granted = new Set<string>();
  readonly user = () => null;
  readonly activeOrganization = () => ({
    id: 'org-1',
    name: 'Acme',
    slug: 'acme',
    role: 'owner' as const,
  });
  grant(...permissions: string[]): void {
    this.granted = new Set(permissions);
  }
  can(permission: string): boolean {
    return this.granted.has(permission);
  }
}

const EMPTY: ProjectListResponse = { items: [], total: 0, limit: 12, offset: 0 };

describe('ProjectListComponent', () => {
  let fixture: ComponentFixture<ProjectListComponent>;
  let httpMock: HttpTestingController;
  let auth: FakeAuthService;

  beforeEach(() => {
    auth = new FakeAuthService();
    TestBed.configureTestingModule({
      imports: [ProjectListComponent],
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

  function create(): void {
    fixture = TestBed.createComponent(ProjectListComponent);
    fixture.detectChanges();
  }

  async function settle(response: ProjectListResponse): Promise<void> {
    httpMock
      .expectOne((r) => r.url === '/api/v1/projects')
      .flush(response);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('lists the projects the API returns', async () => {
    auth.grant('project:read');
    create();
    await settle({
      items: [
        {
          id: 'p1',
          name: 'Payments Platform',
          slug: 'payments-platform',
          description: 'Billing rebuild',
          status: 'active',
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-02T00:00:00Z',
        },
      ],
      total: 1,
      limit: 12,
      offset: 0,
    });

    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('Payments Platform');
    expect(text).toContain('payments-platform');
    expect(text).toContain('Billing rebuild');
    expect(text).toContain('Acme');
  });

  it('offers to create the first project when there are none', async () => {
    auth.grant('project:read', 'project:create');
    create();
    await settle(EMPTY);

    expect(fixture.nativeElement.textContent).toContain('No projects yet');
    expect(fixture.nativeElement.textContent).toContain(
      'Create your first project',
    );
  });

  it('hides the create action from someone without the permission', async () => {
    auth.grant('project:read');
    create();
    await settle(EMPTY);

    // The server would refuse anyway; this keeps the UI from offering a
    // button that can only produce a 403.
    expect(fixture.nativeElement.textContent).not.toContain('New project');
    expect(fixture.nativeElement.textContent).not.toContain(
      'Create your first project',
    );
  });

  it('reports a load failure with a retry instead of an empty list', async () => {
    auth.grant('project:read');
    create();
    httpMock
      .expectOne((r) => r.url === '/api/v1/projects')
      .flush(
        {
          type: 'https://devforge.ai/problems/forbidden',
          title: 'Forbidden',
          status: 403,
          detail: 'Your role does not allow that.',
        },
        { status: 403, statusText: 'Forbidden' },
      );
    await fixture.whenStable();
    fixture.detectChanges();

    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('Could not load projects');
    expect(text).toContain('Your role does not allow that.');
    expect(text).not.toContain('No projects yet');
  });

  it('refetches with a status filter when one is chosen', async () => {
    auth.grant('project:read');
    create();
    await settle(EMPTY);

    const select: HTMLSelectElement =
      fixture.nativeElement.querySelector('select');
    select.value = 'active';
    select.dispatchEvent(new Event('change'));
    await fixture.whenStable();

    const request = httpMock.expectOne(
      (r) => r.params.get('status') === 'active',
    );
    request.flush(EMPTY);
    await fixture.whenStable();
  });
});
