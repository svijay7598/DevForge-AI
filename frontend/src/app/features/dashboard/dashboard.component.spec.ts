import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { ReadinessResponse } from '@models/health.models';
import { DashboardStats } from '@models/project.models';
import { DashboardComponent } from './dashboard.component';

const STATS_URL = '/api/v1/projects/stats';

const EMPTY_STATS: DashboardStats = {
  total_projects: 0,
  active_projects: 0,
  draft_projects: 0,
  archived_projects: 0,
  organization_members: 1,
};

describe('DashboardComponent', () => {
  let fixture: ComponentFixture<DashboardComponent>;
  let httpMock: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [DashboardComponent],
      providers: [
        provideZonelessChangeDetection(),
        // AuthService injects Router; the dashboard reads the signed-in user
        // from it for the greeting.
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
      ],
    });
    fixture = TestBed.createComponent(DashboardComponent);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => httpMock.verify({ ignoreCancelled: true }));

  function flushStats(stats: DashboardStats = EMPTY_STATS): void {
    httpMock.expectOne(STATS_URL).flush(stats);
  }

  function flushHealth(report: ReadinessResponse): void {
    fixture.detectChanges();
    httpMock.expectOne('/readyz').flush(report);
    httpMock.expectOne('/healthz').flush({
      status: 'ok',
      app: 'DevForge AI',
      version: '0.1.0',
      environment: 'development',
    });
    fixture.detectChanges();
  }

  it('renders one card per dependency with its live status', async () => {
    flushHealth({
      status: 'ok',
      ready: true,
      components: [
        { name: 'postgres', status: 'ok', detail: null },
        { name: 'pgvector', status: 'ok', detail: 'v0.8.7' },
        { name: 'redis', status: 'ok', detail: null },
      ],
    });
    flushStats();
    await fixture.whenStable();
    fixture.detectChanges();

    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('PostgreSQL');
    expect(text).toContain('pgvector');
    expect(text).toContain('Redis');
    expect(text).toContain('v0.8.7');
  });

  it('surfaces a degraded dependency rather than hiding it', async () => {
    flushHealth({
      status: 'down',
      ready: false,
      components: [
        { name: 'postgres', status: 'ok', detail: null },
        { name: 'redis', status: 'down', detail: 'ConnectionError' },
      ],
    });
    flushStats();
    await fixture.whenStable();
    fixture.detectChanges();

    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('Down');
    expect(text).toContain('ConnectionError');
  });

  it('shows an actionable message when the API is unreachable', async () => {
    fixture.detectChanges();
    httpMock
      .expectOne('/readyz')
      .error(new ProgressEvent('error'), { status: 0 });
    httpMock
      .expectOne('/healthz')
      .error(new ProgressEvent('error'), { status: 0 });
    httpMock
      .expectOne(STATS_URL)
      .error(new ProgressEvent('error'), { status: 0 });
    await fixture.whenStable();
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain('Cannot reach the API');
  });

  it('displays the backend version once liveness resolves', async () => {
    flushHealth({ status: 'ok', ready: true, components: [] });
    flushStats();
    await fixture.whenStable();
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain('v0.1.0');
  });

  it('renders real project counters from the API, not placeholders', async () => {
    flushHealth({ status: 'ok', ready: true, components: [] });
    flushStats({
      total_projects: 7,
      active_projects: 4,
      draft_projects: 2,
      archived_projects: 1,
      organization_members: 3,
    });
    await fixture.whenStable();
    fixture.detectChanges();

    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('Projects');
    expect(text).toContain('7');
    expect(text).toContain('Team members');
    expect(text).toContain('3');
  });

  it('reports a counter failure without breaking the health panel', async () => {
    flushHealth({
      status: 'ok',
      ready: true,
      components: [{ name: 'postgres', status: 'ok', detail: null }],
    });
    httpMock.expectOne(STATS_URL).flush(
      {
        type: 'https://devforge.ai/problems/forbidden',
        title: 'Forbidden',
        status: 403,
        detail: 'You do not have access to this organization.',
      },
      { status: 403, statusText: 'Forbidden' },
    );
    await fixture.whenStable();
    fixture.detectChanges();

    const text: string = fixture.nativeElement.textContent;
    expect(text).toContain('You do not have access to this organization.');
    // The health panel is unaffected by a counters failure.
    expect(text).toContain('PostgreSQL');
  });
});
