import {
  ChangeDetectionStrategy,
  Component,
  inject,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';
import { firstValueFrom } from 'rxjs';

import { ProjectsApi } from '@core/api/projects.api';
import { ProjectSummary } from '@models/project.models';
import { problemMessage } from '@shared/utils/problem-detail';
import { DOCUMENT_STYLES } from './document.styles';

/**
 * The sidebar's entry point to documents.
 *
 * Documents belong to a project — there is no useful organisation-wide
 * document list, because every downstream agent works within one project —
 * so this screen picks the project rather than pretending to a flat
 * corpus that does not exist.
 */
@Component({
  selector: 'df-document-hub',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink],
  template: `
    <div class="page-head">
      <div>
        <h1>Documents</h1>
        <p>Choose a project to upload and review its requirement documents.</p>
      </div>
    </div>

    @if (loading()) {
      <p class="state" role="status">Loading projects…</p>
    } @else if (error(); as message) {
      <div class="state" role="alert">
        <h2>Could not load projects</h2>
        <p>{{ message }}</p>
      </div>
    } @else if (projects().length === 0) {
      <div class="state">
        <h2>No projects yet</h2>
        <p>Documents live inside a project. Create one first.</p>
        <a class="df-btn-primary" routerLink="/projects/new">New project</a>
      </div>
    } @else {
      <div class="grid">
        @for (project of projects(); track project.id) {
          <article class="card">
            <h2>
              <a [routerLink]="['/projects', project.id, 'documents']">
                {{ project.name }}
              </a>
            </h2>
            <p class="slug">{{ project.slug }}</p>
            <p class="description">
              {{ project.description || 'No description yet.' }}
            </p>
            <div class="row">
              <span class="spacer"></span>
              <a
                class="df-btn-quiet"
                [routerLink]="['/projects', project.id, 'documents']"
              >
                Open documents
              </a>
            </div>
          </article>
        }
      </div>
    }
  `,
  styles: [DOCUMENT_STYLES],
})
export class DocumentHubComponent {
  private readonly api = inject(ProjectsApi);

  protected readonly projects = signal<readonly ProjectSummary[]>([]);
  protected readonly loading = signal(true);
  protected readonly error = signal<string | null>(null);

  constructor() {
    void this.load();
  }

  private async load(): Promise<void> {
    try {
      const listing = await firstValueFrom(this.api.list({ limit: 100 }));
      this.projects.set(listing.items);
    } catch (caught) {
      this.error.set(problemMessage(caught, 'Could not load projects.'));
    } finally {
      this.loading.set(false);
    }
  }
}
