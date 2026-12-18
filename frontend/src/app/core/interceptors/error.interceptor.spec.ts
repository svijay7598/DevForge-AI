import { HttpClient, provideHttpClient, withInterceptors } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { describe, expect, it, beforeEach, afterEach } from 'vitest';

import { NotificationService } from '@core/services/notification.service';
import { errorInterceptor } from './error.interceptor';

describe('errorInterceptor', () => {
  let http: HttpClient;
  let httpMock: HttpTestingController;
  let notifications: NotificationService;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withInterceptors([errorInterceptor])),
        provideHttpClientTesting(),
      ],
    });
    http = TestBed.inject(HttpClient);
    httpMock = TestBed.inject(HttpTestingController);
    notifications = TestBed.inject(NotificationService);
  });

  afterEach(() => httpMock.verify());

  it('turns an RFC 7807 body into a toast carrying the correlation id', () => {
    http.get('/api/v1/projects/42').subscribe({ error: () => undefined });

    httpMock.expectOne('/api/v1/projects/42').flush(
      {
        type: 'https://devforge.ai/problems/not-found',
        title: 'Not Found',
        status: 404,
        detail: 'Project 42 does not exist',
        correlation_id: 'cid-abc',
      },
      { status: 404, statusText: 'Not Found' },
    );

    const toasts = notifications.toasts();
    expect(toasts.length).toBe(1);
    expect(toasts[0].message).toBe('Project 42 does not exist');
    expect(toasts[0].correlationId).toBe('cid-abc');
    expect(toasts[0].kind).toBe('error');
  });

  it('reports an unreachable backend distinctly', () => {
    http.get('/api/v1/projects').subscribe({ error: () => undefined });

    httpMock
      .expectOne('/api/v1/projects')
      .error(new ProgressEvent('error'), { status: 0 });

    expect(notifications.toasts()[0].message).toContain('Cannot reach');
  });

  it('falls back to a generic message for a non-problem body', () => {
    http.get('/api/v1/projects').subscribe({ error: () => undefined });

    httpMock
      .expectOne('/api/v1/projects')
      .flush('<html>gateway error</html>', {
        status: 502,
        statusText: 'Bad Gateway',
      });

    expect(notifications.toasts()[0].message).toContain('502');
  });

  it('stays silent on success', () => {
    http.get('/api/v1/projects').subscribe();
    httpMock.expectOne('/api/v1/projects').flush([]);
    expect(notifications.toasts().length).toBe(0);
  });
});
