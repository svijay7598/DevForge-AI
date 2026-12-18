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
import { Project } from '@models/project.models';
import { ProjectDetailComponent } from './project-detail.component';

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
}

const PROJECT: Project = {
  id: 'p1',
  name: 'Payments Platform',
  slug: 'payments-platform',
  description: 'Billing rebuild',
  status: 'active',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
  organization_id: 'org-1',
  created_by_id: 'user-1',
  settings: { tech_stack: { backend: 'fastapi' }, llm_preferences: {} },
  members: [
    {
      user_id: 'user-1',
      email: 'dev@example.com',
      full_name: 'Dev Example',
      role: 'maintainer',
    },
  ],
};

describe('ProjectDetailComponent', () => {
  let fixture: ComponentFixture<ProjectDetailComponent>;
  let httpMock: HttpTestingController;
  let auth: FakeAuthService;

  beforeEach(() => {
    auth = new FakeAuthService();
    TestBed.configureTestingModule({
      imports: [ProjectDetailComponent],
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

  /**
   * Mirrors what the router does with `withComponentInputBinding()`: the
   * input is set *after* construction. Reading `id()` in the constructor
   * therefore throws, and the component reported it as "could not load the
   * project" — the toast said the project was created and the very next
   * screen said it did not exist. This is that regression.
   */
  function createWithRouteInput(id: string): void {
    fixture = TestBed.createComponent(ProjectDetailComponent);
    fixture.componentRef.setInput('id', id);
    fixture.detectChanges();
  }

  it('requests the project named by the route input', async () => {
    auth.grant('project:read');
    createWithRouteInput('p1');

    const request = httpMock.expectOne('/api/v1/projects/p1');
    expect(request.request.method).toBe('GET');
    request.flush(PROJECT);
    await fixture.whenStable();
    fixture.detectChanges();

    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('Payments Platform');
    expect(text).toContain('payments-platform');
    expect(text).not.toContain('Could not load this project');
  });

  it('renders members and settings', async () => {
    auth.grant('project:read');
    createWithRouteInput('p1');
    httpMock.expectOne('/api/v1/projects/p1').flush(PROJECT);
    await fixture.whenStable();
    fixture.detectChanges();

    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('Dev Example');
    expect(text).toContain('maintainer');
    expect(text).toContain('fastapi');
  });

  it('hides edit and archive from someone without the permissions', async () => {
    auth.grant('project:read');
    createWithRouteInput('p1');
    httpMock.expectOne('/api/v1/projects/p1').flush(PROJECT);
    await fixture.whenStable();
    fixture.detectChanges();

    const text: string = fixture.nativeElement.textContent;
    expect(text).not.toContain('Edit');
    expect(text).not.toContain('Archive');
  });

  it('shows edit and archive to a maintainer', async () => {
    auth.grant('project:read', 'project:update', 'project:delete');
    createWithRouteInput('p1');
    httpMock.expectOne('/api/v1/projects/p1').flush(PROJECT);
    await fixture.whenStable();
    fixture.detectChanges();

    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('Edit');
    expect(text).toContain('Archive');
  });

  it('reports a genuine load failure using the API message', async () => {
    auth.grant('project:read');
    createWithRouteInput('missing');
    httpMock.expectOne('/api/v1/projects/missing').flush(
      {
        type: 'https://devforge.ai/problems/not-found',
        title: 'Not Found',
        status: 404,
        detail: 'Project missing was not found.',
      },
      { status: 404, statusText: 'Not Found' },
    );
    await fixture.whenStable();
    fixture.detectChanges();

    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('Could not load this project');
    expect(text).toContain('Project missing was not found.');
  });
});
