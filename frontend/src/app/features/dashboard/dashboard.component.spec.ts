import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { describe, expect, it, beforeEach, afterEach } from 'vitest';

import { ReadinessResponse } from '@models/health.models';
import { DashboardComponent } from './dashboard.component';

describe('DashboardComponent', () => {
  let fixture: ComponentFixture<DashboardComponent>;
  let httpMock: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [DashboardComponent],
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
      ],
    });
    fixture = TestBed.createComponent(DashboardComponent);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => httpMock.verify({ ignoreCancelled: true }));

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
    await fixture.whenStable();
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain('Cannot reach the API');
  });

  it('displays the backend version once liveness resolves', async () => {
    flushHealth({ status: 'ok', ready: true, components: [] });
    await fixture.whenStable();
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain('v0.1.0');
  });
});
