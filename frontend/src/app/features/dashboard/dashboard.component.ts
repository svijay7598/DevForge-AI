import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
  Subject,
  catchError,
  interval,
  merge,
  of,
  startWith,
  switchMap,
} from 'rxjs';

import { HealthApi } from '@core/api/health.api';
import { ComponentHealth, LivenessResponse, ReadinessResponse } from '@models/health.models';
import { StatusBadgeComponent } from '@shared/ui/status-badge.component';

const POLL_INTERVAL_MS = 10_000;

/**
 * Phase 1 dashboard: live platform health.
 *
 * The product metrics from the spec (projects, documents, requirements,
 * token spend) are intentionally absent rather than faked — they arrive with
 * the phases that produce the data. What this screen proves today is that the
 * Angular app genuinely reaches the API and reflects real backend state,
 * which is the Phase 1 acceptance criterion.
 */
@Component({
  selector: 'df-dashboard',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusBadgeComponent],
  template: `
    <header class="head">
      <div>
        <h1>Platform health</h1>
        <p class="df-muted">
          Live status of the services DevForge AI depends on. Refreshes every
          {{ pollSeconds }} seconds.
        </p>
      </div>
      <button type="button" class="df-btn" (click)="refresh()">Refresh</button>
    </header>

    @if (liveness(); as info) {
      <p class="df-muted build">
        {{ info.app }} v{{ info.version }} · {{ info.environment }}
      </p>
    }

    @if (loading() && !readiness()) {
      <div class="grid" aria-busy="true">
        @for (i of skeletons; track i) {
          <div class="df-card skeleton-card">
            <div class="df-skeleton" style="height: 14px; width: 45%"></div>
            <div class="df-skeleton" style="height: 22px; width: 70%"></div>
          </div>
        }
      </div>
    } @else if (unreachable()) {
      <div class="df-card error-card" role="alert">
        <h2>Cannot reach the API</h2>
        <p class="df-muted">
          The backend is not responding. Start it with
          <code>make dev</code>, then refresh.
        </p>
        <button type="button" class="df-btn df-btn--primary" (click)="refresh()">
          Try again
        </button>
      </div>
    } @else if (readiness(); as report) {
      <div class="summary df-card">
        <span>Overall</span>
        <df-status-badge [status]="report.status" />
      </div>

      <div class="grid">
        @for (component of report.components; track component.name) {
          <article class="df-card">
            <div class="row">
              <h2>{{ displayName(component) }}</h2>
              <df-status-badge [status]="component.status" />
            </div>
            <p class="detail df-muted">{{ component.detail ?? '—' }}</p>
          </article>
        }
      </div>
    }
  `,
  styles: [
    `
      .head {
        display: flex;
        align-items: flex-start;
        justify-content: space-between;
        gap: 1rem;
        margin-bottom: 0.4rem;
      }
      .head p { margin: 0.25rem 0 0; }
      .build {
        margin: 0 0 1.1rem;
        font-size: 0.8rem;
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      }
      .summary {
        display: flex;
        align-items: center;
        justify-content: space-between;
        margin-bottom: 1rem;
        font-weight: 600;
      }
      .grid {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
        gap: 0.9rem;
      }
      .row {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 0.5rem;
      }
      h2 { font-size: 0.95rem; }
      .detail {
        margin: 0.5rem 0 0;
        font-size: 0.8rem;
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      }
      .skeleton-card { display: flex; flex-direction: column; gap: 0.6rem; }
      .error-card {
        display: flex;
        flex-direction: column;
        align-items: flex-start;
        gap: 0.7rem;
        border-left: 3px solid var(--danger);
      }
    `,
  ],
})
export class DashboardComponent {
  private readonly api = inject(HealthApi);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly pollSeconds = POLL_INTERVAL_MS / 1000;
  protected readonly skeletons = [0, 1, 2];

  protected readonly readiness = signal<ReadinessResponse | null>(null);
  protected readonly liveness = signal<LivenessResponse | null>(null);
  protected readonly loading = signal(true);
  protected readonly unreachable = signal(false);

  private readonly manualRefresh = new Subject<void>();

  constructor() {
    // One subscription drives both the poll and the Refresh button, so the
    // two can never disagree about the displayed state.
    merge(interval(POLL_INTERVAL_MS), this.manualRefresh)
      .pipe(
        startWith(0),
        // The error is caught *inside* switchMap. If it escaped to the outer
        // stream the subscription would terminate and polling would stop for
        // good after the first backend hiccup.
        switchMap(() =>
          this.api.readiness().pipe(catchError(() => of(null))),
        ),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe((report) => {
        this.unreachable.set(report === null);
        if (report !== null) {
          this.readiness.set(report);
        }
        this.loading.set(false);
      });

    this.api
      .liveness()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (info) => this.liveness.set(info),
        error: () => this.liveness.set(null),
      });
  }

  protected refresh(): void {
    this.manualRefresh.next();
  }

  protected displayName(component: ComponentHealth): string {
    const names: Record<string, string> = {
      postgres: 'PostgreSQL',
      pgvector: 'pgvector',
      redis: 'Redis',
    };
    return names[component.name] ?? component.name;
  }
}
