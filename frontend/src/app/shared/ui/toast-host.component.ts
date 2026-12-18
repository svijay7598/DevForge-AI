import { ChangeDetectionStrategy, Component, inject } from '@angular/core';

import { NotificationService } from '@core/services/notification.service';

@Component({
  selector: 'df-toast-host',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="host" role="status" aria-live="polite">
      @for (toast of notifications.toasts(); track toast.id) {
        <div class="toast" [attr.data-kind]="toast.kind">
          <div class="body">
            <p class="message">{{ toast.message }}</p>
            @if (toast.correlationId) {
              <p class="cid">Reference: {{ toast.correlationId }}</p>
            }
          </div>
          <button
            type="button"
            class="close"
            [attr.aria-label]="'Dismiss: ' + toast.message"
            (click)="notifications.dismiss(toast.id)"
          >
            &times;
          </button>
        </div>
      }
    </div>
  `,
  styles: [
    `
      .host {
        position: fixed;
        right: 1rem;
        bottom: 1rem;
        display: flex;
        flex-direction: column;
        gap: 0.5rem;
        z-index: 1000;
        max-width: min(420px, calc(100vw - 2rem));
      }
      .toast {
        display: flex;
        align-items: flex-start;
        gap: 0.75rem;
        padding: 0.7rem 0.85rem;
        border-radius: var(--radius);
        border: 1px solid var(--border);
        border-left-width: 3px;
        background: var(--surface-2);
        box-shadow: var(--shadow);
      }
      .toast[data-kind='error'] { border-left-color: var(--danger); }
      .toast[data-kind='success'] { border-left-color: var(--ok); }
      .toast[data-kind='info'] { border-left-color: var(--accent); }
      .body { flex: 1; }
      .message { margin: 0; }
      .cid {
        margin: 0.25rem 0 0;
        font-size: 0.75rem;
        color: var(--text-3);
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      }
      .close {
        background: none;
        border: none;
        color: var(--text-2);
        font-size: 1.1rem;
        line-height: 1;
        cursor: pointer;
        padding: 0 0.15rem;
      }
    `,
  ],
})
export class ToastHostComponent {
  protected readonly notifications = inject(NotificationService);
}
