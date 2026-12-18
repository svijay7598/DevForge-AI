import { TestBed } from '@angular/core/testing';
import { describe, expect, it, beforeEach } from 'vitest';

import { NotificationService } from './notification.service';

describe('NotificationService', () => {
  let service: NotificationService;

  beforeEach(() => {
    TestBed.configureTestingModule({});
    service = TestBed.inject(NotificationService);
  });

  it('starts empty', () => {
    expect(service.toasts()).toEqual([]);
  });

  it('adds a toast and returns its id', () => {
    const id = service.error('something broke', 'cid-1');
    const toasts = service.toasts();
    expect(toasts.length).toBe(1);
    expect(toasts[0].id).toBe(id);
    expect(toasts[0].kind).toBe('error');
    expect(toasts[0].correlationId).toBe('cid-1');
  });

  it('dismisses only the requested toast', () => {
    const first = service.error('one');
    service.success('two');
    service.dismiss(first);

    const remaining = service.toasts();
    expect(remaining.length).toBe(1);
    expect(remaining[0].message).toBe('two');
  });

  it('issues unique ids', () => {
    expect(service.error('a')).not.toBe(service.error('b'));
  });

  it('clears everything', () => {
    service.error('a');
    service.success('b');
    service.clear();
    expect(service.toasts()).toEqual([]);
  });
});
