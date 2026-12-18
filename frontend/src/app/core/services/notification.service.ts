import { Injectable, signal } from '@angular/core';

export type ToastKind = 'info' | 'success' | 'error';

export interface Toast {
  readonly id: number;
  readonly kind: ToastKind;
  readonly message: string;
  readonly correlationId?: string;
}

@Injectable({ providedIn: 'root' })
export class NotificationService {
  private nextId = 1;
  private readonly items = signal<readonly Toast[]>([]);

  /** Read-only view for the toast host. */
  readonly toasts = this.items.asReadonly();

  show(kind: ToastKind, message: string, correlationId?: string): number {
    const id = this.nextId++;
    this.items.update((list) => [...list, { id, kind, message, correlationId }]);
    return id;
  }

  error(message: string, correlationId?: string): number {
    return this.show('error', message, correlationId);
  }

  success(message: string): number {
    return this.show('success', message);
  }

  dismiss(id: number): void {
    this.items.update((list) => list.filter((t) => t.id !== id));
  }

  clear(): void {
    this.items.set([]);
  }
}
