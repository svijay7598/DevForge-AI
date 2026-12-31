import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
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
import { ProjectsApi } from '@core/api/projects.api';
import { AuthService } from '@core/services/auth.service';
import {
  ComponentHealth,
  LivenessResponse,
  ReadinessResponse,
} from '@models/health.models';
import { DashboardStats } from '@models/project.models';
import { StatusBadgeComponent } from '@shared/ui/status-badge.component';
import { problemMessage } from '@shared/utils/problem-detail';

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
  imports: [StatusBadgeComponent, RouterLink],
  template: `
    <header class="head">
      <div>
        <h1>Welcome back, {{ firstName() }}</h1>
        <p class="df-muted">{{ organizationLine() }}</p>
      </div>
      <a class="df-btn df-btn--primary" routerLink="/projects">View projects</a>
    </header>

    @if (statsError(); as message) {
      <div class="df-card error-card" role="alert">
        <h2>Could not load your workspace</h2>
        <p class="df-muted">{{ message }}</p>
      </div>
    } @else {
      <div class="grid counters">
        @for (counter of counters(); track counter.label) {
          <article class="df-card counter">
            <span class="df-muted label">{{ counter.label }}</span>
            @if (stats() === null) {
              <div class="df-skeleton" style="height: 26px; width: 40%"></div>
            } @else {
              <strong class="value">{{ counter.value }}</strong>
            }
          </article>
        }
      </div>
    }

    <header class="head section-head">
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
      .counters { margin-bottom: 1.6rem; }
      .counter { display: flex; flex-direction: column; gap: 0.35rem; }
      .counter .label { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; }
      .counter .value { font-size: 1.6rem; line-height: 1.1; }
      .section-head { margin-top: 0.4rem; padding-top: 1.2rem; border-top: 1px solid var(--border); }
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
  private readonly projects = inject(ProjectsApi);
  private readonly auth = inject(AuthService);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly pollSeconds = POLL_INTERVAL_MS / 1000;
  protected readonly skeletons = [0, 1, 2];

  protected readonly readiness = signal<ReadinessResponse | null>(null);
  protected readonly liveness = signal<LivenessResponse | null>(null);
  protected readonly loading = signal(true);
  protected readonly unreachable = signal(false);
  protected readonly stats = signal<DashboardStats | null>(null);
  protected readonly statsError = signal<string | null>(null);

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

    // Counters are fetched once rather than polled: project counts change
    // when the user acts, not on their own, so a ten-second poll would be
    // traffic with no new information in it.
    this.projects
      .stats()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (value) => this.stats.set(value),
        error: (caught: unknown) =>
          this.statsError.set(
            problemMessage(caught, 'Could not load your workspace.'),
          ),
      });
  }

  protected firstName(): string {
    const name = this.auth.user()?.full_name ?? '';
    return name.split(' ')[0] || 'there';
  }

  protected organizationLine(): string {
    const org = this.auth.activeOrganization();
    return org
      ? `Your workspace in ${org.name}.`
      : 'Your workspace.';
  }

  /**
   * Only counters backed by real data. Documents, requirements and token
   * spend arrive with the phases that produce them rather than being
   * rendered as zeros that look like measurements.
   */
  protected counters(): readonly { label: string; value: number }[] {
    const current = this.stats();
    return [
      { label: 'Projects', value: current?.total_projects ?? 0 },
      { label: 'Active', value: current?.active_projects ?? 0 },
      { label: 'Draft', value: current?.draft_projects ?? 0 },
      { label: 'Team members', value: current?.organization_members ?? 0 },
    ];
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
