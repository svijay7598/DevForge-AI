import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { describe, expect, it, beforeEach, afterEach } from 'vitest';

import { errorInterceptor } from '@core/interceptors/error.interceptor';
import { NotificationService } from '@core/services/notification.service';
import { ReadinessResponse } from '@models/health.models';
import { HealthApi } from './health.api';

describe('HealthApi', () => {
  let api: HealthApi;
  let httpMock: HttpTestingController;
  let notifications: NotificationService;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withInterceptors([errorInterceptor])),
        provideHttpClientTesting(),
      ],
    });
    api = TestBed.inject(HealthApi);
    httpMock = TestBed.inject(HttpTestingController);
    notifications = TestBed.inject(NotificationService);
  });

  afterEach(() => httpMock.verify());

  it('requests the readiness endpoint', () => {
    api.readiness().subscribe();
    const req = httpMock.expectOne('/readyz');
    expect(req.request.method).toBe('GET');
    req.flush(healthyReport());
  });

  it('unwraps a 503 into a normal degraded report', () => {
    let received: ReadinessResponse | undefined;
    api.readiness().subscribe((r) => (received = r));

    httpMock.expectOne('/readyz').flush(degradedReport(), {
      status: 503,
      statusText: 'Service Unavailable',
    });

    expect(received?.ready).toBe(false);
    expect(received?.components.find((c) => c.name === 'redis')?.status).toBe(
      'down',
    );
  });

  it('does not raise an error toast for a 503 readiness response', () => {
    api.readiness().subscribe();
    httpMock.expectOne('/readyz').flush(degradedReport(), {
      status: 503,
      statusText: 'Service Unavailable',
    });

    // A degraded dependency is rendered on the dashboard, not toasted.
    expect(notifications.toasts().length).toBe(0);
  });

  it('propagates a genuine transport failure', () => {
    let errored = false;
    api.readiness().subscribe({ error: () => (errored = true) });

    httpMock
      .expectOne('/readyz')
      .error(new ProgressEvent('error'), { status: 0 });

    expect(errored).toBe(true);
  });

  it('requests the liveness endpoint', () => {
    api.liveness().subscribe();
    const req = httpMock.expectOne('/healthz');
    expect(req.request.method).toBe('GET');
    req.flush({
      status: 'ok',
      app: 'DevForge AI',
      version: '0.1.0',
      environment: 'development',
    });
  });
});

function healthyReport(): ReadinessResponse {
  return {
    status: 'ok',
    ready: true,
    components: [
      { name: 'postgres', status: 'ok', detail: null },
      { name: 'pgvector', status: 'ok', detail: 'v0.8.7' },
      { name: 'redis', status: 'ok', detail: null },
    ],
  };
}

function degradedReport(): ReadinessResponse {
  return {
    status: 'down',
    ready: false,
    components: [
      { name: 'postgres', status: 'ok', detail: null },
      { name: 'redis', status: 'down', detail: 'ConnectionError' },
    ],
  };
}
