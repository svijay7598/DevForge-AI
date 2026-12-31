import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { firstValueFrom } from 'rxjs';

import { ProjectsApi } from '@core/api/projects.api';
import { AuthService } from '@core/services/auth.service';
import {
  PROJECT_STATUSES,
  ProjectStatus,
  ProjectSummary,
} from '@models/project.models';
import { StatusBadgeComponent } from '@shared/ui/status-badge.component';
import { problemMessage } from '@shared/utils/problem-detail';
import { PROJECT_STYLES } from './project.styles';

const PAGE_SIZE = 12;

@Component({
  selector: 'df-project-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, FormsModule, StatusBadgeComponent],
  template: `
    <div class="page-head">
      <div>
        <h1>Projects</h1>
        <p>Everything you are building in {{ organizationName() }}.</p>
      </div>
      <div class="spacer"></div>
      @if (canCreate()) {
        <a class="df-btn-primary" routerLink="/projects/new">New project</a>
      }
    </div>

    <div class="toolbar">
      <input
        type="search"
        placeholder="Search by name"
        aria-label="Search projects by name"
        [ngModel]="search()"
        (ngModelChange)="onSearchChange($event)"
      />
      <select
        aria-label="Filter by status"
        [ngModel]="status()"
        (ngModelChange)="onStatusChange($event)"
      >
        <option value="">All statuses</option>
        @for (option of statuses; track option) {
          <option [value]="option">{{ option }}</option>
        }
      </select>
    </div>

    @if (loading()) {
      <p class="state" role="status">Loading projects…</p>
    } @else if (error(); as message) {
      <div class="state" role="alert">
        <h2>Could not load projects</h2>
        <p>{{ message }}</p>
        <button type="button" class="df-btn-quiet" (click)="reload()">
          Try again
        </button>
      </div>
    } @else if (projects().length === 0) {
      <div class="state">
        <h2>{{ isFiltered() ? 'No matches' : 'No projects yet' }}</h2>
        <p>
          {{
            isFiltered()
              ? 'No project matches those filters.'
              : 'A project is the container for the documents, requirements and generated code of one piece of work.'
          }}
        </p>
        @if (!isFiltered() && canCreate()) {
          <a class="df-btn-primary" routerLink="/projects/new">
            Create your first project
          </a>
        }
      </div>
    } @else {
      <div class="grid">
        @for (project of projects(); track project.id) {
          <article class="card">
            <h2>
              <a [routerLink]="['/projects', project.id]">{{ project.name }}</a>
            </h2>
            <span class="slug">{{ project.slug }}</span>
            @if (project.description) {
              <p class="description">{{ project.description }}</p>
            }
            <div class="row">
              <df-status-badge
                [status]="badgeStatus(project.status)"
                [label]="project.status"
              />
              <span class="spacer"></span>
              <a class="df-btn-quiet" [routerLink]="['/projects', project.id]">
                Open
              </a>
            </div>
          </article>
        }
      </div>

      <div class="pager">
        <span>
          Showing {{ offset() + 1 }}–{{ offset() + projects().length }} of
          {{ total() }}
        </span>
        <span class="spacer"></span>
        <button
          type="button"
          class="df-btn-quiet"
          [disabled]="offset() === 0"
          (click)="previousPage()"
        >
          Previous
        </button>
        <button
          type="button"
          class="df-btn-quiet"
          [disabled]="offset() + projects().length >= total()"
          (click)="nextPage()"
        >
          Next
        </button>
      </div>
    }
  `,
  styles: [PROJECT_STYLES],
})
export class ProjectListComponent {
  private readonly api = inject(ProjectsApi);
  private readonly auth = inject(AuthService);

  protected readonly statuses = PROJECT_STATUSES;
  protected readonly projects = signal<readonly ProjectSummary[]>([]);
  protected readonly total = signal(0);
  protected readonly offset = signal(0);
  protected readonly loading = signal(true);
  protected readonly error = signal<string | null>(null);
  protected readonly search = signal('');
  protected readonly status = signal<ProjectStatus | ''>('');

  /** Debounce handle for the search box. */
  private searchTimer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    void this.load();
  }

  protected organizationName(): string {
    return this.auth.activeOrganization()?.name ?? 'your organization';
  }

  protected canCreate(): boolean {
    return this.auth.can('project:create');
  }

  protected isFiltered(): boolean {
    return this.search().trim() !== '' || this.status() !== '';
  }

  protected badgeStatus(status: ProjectStatus): 'ok' | 'degraded' | 'down' {
    // Reuses the Phase 1 badge: active reads as healthy, draft as in-progress,
    // archived as inactive.
    if (status === 'active') return 'ok';
    if (status === 'draft') return 'degraded';
    return 'down';
  }

  protected onSearchChange(value: string): void {
    this.search.set(value);
    clearTimeout(this.searchTimer);
    // Typing must not fire a request per keystroke.
    this.searchTimer = setTimeout(() => {
      this.offset.set(0);
      void this.load();
    }, 300);
  }

  protected onStatusChange(value: ProjectStatus | ''): void {
    this.status.set(value);
    this.offset.set(0);
    void this.load();
  }

  protected previousPage(): void {
    this.offset.update((current) => Math.max(0, current - PAGE_SIZE));
    void this.load();
  }

  protected nextPage(): void {
    this.offset.update((current) => current + PAGE_SIZE);
    void this.load();
  }

  protected reload(): void {
    void this.load();
  }

  private async load(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const page = await firstValueFrom(
        this.api.list({
          search: this.search(),
          status: this.status() || null,
          limit: PAGE_SIZE,
          offset: this.offset(),
        }),
      );
      this.projects.set(page.items);
      this.total.set(page.total);
    } catch (caught) {
      this.error.set(problemMessage(caught, 'Could not load projects.'));
    } finally {
      this.loading.set(false);
    }
  }
}
