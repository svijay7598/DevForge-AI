import { DatePipe } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  effect,
  inject,
  input,
  signal,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { firstValueFrom } from 'rxjs';

import { ProjectsApi } from '@core/api/projects.api';
import { AuthService } from '@core/services/auth.service';
import { NotificationService } from '@core/services/notification.service';
import { Project, ProjectStatus } from '@models/project.models';
import { StatusBadgeComponent } from '@shared/ui/status-badge.component';
import { problemMessage } from '@shared/utils/problem-detail';
import { PROJECT_STYLES } from './project.styles';

@Component({
  selector: 'df-project-detail',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, DatePipe, StatusBadgeComponent],
  template: `
    @if (loading()) {
      <p class="state" role="status">Loading project…</p>
    } @else if (error(); as message) {
      <div class="state" role="alert">
        <h2>Could not load this project</h2>
        <p>{{ message }}</p>
        <a class="df-btn-quiet" routerLink="/projects">Back to projects</a>
      </div>
    } @else if (project(); as item) {
      <div class="page-head">
        <div>
          <h1>{{ item.name }}</h1>
          <p>{{ item.description || 'No description yet.' }}</p>
        </div>
        <div class="spacer"></div>
        <a class="df-btn-quiet" [routerLink]="['/projects', item.id, 'documents']">
          Documents
        </a>
        <a class="df-btn-quiet" [routerLink]="['/projects', item.id, 'chat']">
          Ask documents
        </a>
        @if (canUpdate()) {
          <a class="df-btn-quiet" [routerLink]="['/projects', item.id, 'edit']">
            Edit
          </a>
        }
        @if (canDelete()) {
          <button
            type="button"
            class="df-btn-quiet df-btn-danger"
            [disabled]="deleting()"
            (click)="confirmDelete(item)"
          >
            {{ deleting() ? 'Archiving…' : 'Archive' }}
          </button>
        }
      </div>

      <section>
        <h2>Overview</h2>
        <dl class="meta">
          <dt>Status</dt>
          <dd>
            <df-status-badge
              [status]="badgeStatus(item.status)"
              [label]="item.status"
            />
          </dd>
          <dt>Slug</dt>
          <dd><code>{{ item.slug }}</code></dd>
          <dt>Created</dt>
          <dd>{{ item.created_at | date: 'medium' }}</dd>
          <dt>Last updated</dt>
          <dd>{{ item.updated_at | date: 'medium' }}</dd>
        </dl>
      </section>

      <section>
        <h2>Members</h2>
        @if (item.members.length === 0) {
          <p class="state">No one has been added to this project yet.</p>
        } @else {
          <table>
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Email</th>
                <th scope="col">Project role</th>
              </tr>
            </thead>
            <tbody>
              @for (member of item.members; track member.user_id) {
                <tr>
                  <td>{{ member.full_name }}</td>
                  <td>{{ member.email }}</td>
                  <td>{{ member.role }}</td>
                </tr>
              }
            </tbody>
          </table>
        }
      </section>

      <section>
        <h2>Settings</h2>
        <p class="hint">
          Tech stack and model preferences. The agent phases read these; they
          are editable as structured forms from Phase 8.
        </p>
        <pre class="json">{{ settingsJson(item) }}</pre>
      </section>
    }
  `,
  styles: [PROJECT_STYLES],
})
export class ProjectDetailComponent {
  private readonly api = inject(ProjectsApi);
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly notifications = inject(NotificationService);

  /** Bound from the route via withComponentInputBinding(). */
  readonly id = input.required<string>();

  protected readonly project = signal<Project | null>(null);
  protected readonly loading = signal(true);
  protected readonly deleting = signal(false);
  protected readonly error = signal<string | null>(null);

  constructor() {
    // Route inputs are bound *after* construction, so reading id() in the
    // constructor throws for a required input — which the catch below would
    // then report as "could not load the project", hiding the real cause.
    // An effect runs once inputs are set, and re-runs if the user navigates
    // to a different project without the component being recreated.
    effect(() => {
      void this.load(this.id());
    });
  }

  protected canUpdate(): boolean {
    return this.auth.can('project:update');
  }

  protected canDelete(): boolean {
    return this.auth.can('project:delete');
  }

  protected badgeStatus(status: ProjectStatus): 'ok' | 'degraded' | 'down' {
    if (status === 'active') return 'ok';
    if (status === 'draft') return 'degraded';
    return 'down';
  }

  protected settingsJson(item: Project): string {
    return JSON.stringify(
      {
        tech_stack: item.settings?.tech_stack ?? {},
        llm_preferences: item.settings?.llm_preferences ?? {},
      },
      null,
      2,
    );
  }

  /**
   * Archiving is a soft delete server-side, but it still removes the project
   * from every list, so it gets a confirmation.
   */
  protected async confirmDelete(item: Project): Promise<void> {
    const confirmed = confirm(
      `Archive "${item.name}"? It will be hidden from the project list. ` +
        'Nothing is permanently deleted.',
    );
    if (!confirmed) {
      return;
    }

    this.deleting.set(true);
    try {
      await firstValueFrom(this.api.remove(item.id));
      this.notifications.success(`Archived ${item.name}.`);
      await this.router.navigate(['/projects']);
    } catch (caught) {
      this.notifications.error(
        problemMessage(caught, 'Could not archive the project.'),
      );
    } finally {
      this.deleting.set(false);
    }
  }

  private async load(projectId: string): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      this.project.set(await firstValueFrom(this.api.get(projectId)));
    } catch (caught) {
      this.error.set(problemMessage(caught, 'Could not load the project.'));
    } finally {
      this.loading.set(false);
    }
  }
}
