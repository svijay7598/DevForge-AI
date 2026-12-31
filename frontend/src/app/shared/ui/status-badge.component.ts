import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { ComponentStatus } from '@models/health.models';

@Component({
  selector: 'df-status-badge',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="badge" [attr.data-status]="status()">
      <span class="dot" aria-hidden="true"></span>
      <span>{{ text() }}</span>
    </span>
  `,
  styles: [
    `
      .badge {
        display: inline-flex;
        align-items: center;
        gap: 0.4rem;
        padding: 0.15rem 0.55rem;
        border-radius: 999px;
        border: 1px solid var(--border);
        background: var(--surface-2);
        font-size: 0.78rem;
        font-weight: 500;
        text-transform: capitalize;
      }
      .dot {
        width: 7px;
        height: 7px;
        border-radius: 50%;
        background: var(--text-3);
      }
      .badge[data-status='ok'] .dot { background: var(--ok); }
      .badge[data-status='degraded'] .dot { background: var(--warn); }
      .badge[data-status='down'] .dot { background: var(--danger); }
      .badge[data-status='ok'] { color: var(--ok); }
      .badge[data-status='degraded'] { color: var(--warn); }
      .badge[data-status='down'] { color: var(--danger); }
    `,
  ],
})
export class StatusBadgeComponent {
  readonly status = input.required<ComponentStatus>();

  /**
   * Overrides the default wording.
   *
   * The three statuses are a shared visual vocabulary (green / amber / grey),
   * but the words differ by domain: a service is "Operational", a project is
   * "active". Callers outside health monitoring supply their own label.
   */
  readonly label = input<string | null>(null);

  protected readonly text = computed(() => {
    const override = this.label();
    if (override !== null) {
      return override;
    }
    switch (this.status()) {
      case 'ok':
        return 'Operational';
      case 'degraded':
        return 'Degraded';
      case 'down':
        return 'Down';
    }
  });
}
