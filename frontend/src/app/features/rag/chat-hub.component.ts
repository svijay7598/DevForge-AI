import {
  ChangeDetectionStrategy,
  Component,
  inject,
  signal,
} from "@angular/core";
import { RouterLink } from "@angular/router";
import { firstValueFrom } from "rxjs";

import { ProjectsApi } from "@core/api/projects.api";
import { ProjectSummary } from "@models/project.models";
import { problemMessage } from "@shared/utils/problem-detail";
import { RAG_STYLES } from "./rag.styles";

/**
 * The sidebar's entry point to retrieval chat.
 *
 * Mirrors the document hub, and for the same reason: a question is only
 * meaningful inside one project's corpus. There is no organisation-wide
 * "ask everything" screen, because an answer assembled from two unrelated
 * projects would cite documents the reader has no reason to trust against
 * each other.
 */
@Component({
  selector: "df-chat-hub",
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink],
  template: `
    <div class="page-head">
      <div>
        <h1>Ask the documents</h1>
        <p>Choose a project to ask questions about its requirements.</p>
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
        <p>
          Questions are answered from a project's documents. Create one first.
        </p>
        <a class="df-btn-primary" routerLink="/projects/new">New project</a>
      </div>
    } @else {
      <div class="grid">
        @for (project of projects(); track project.id) {
          <article class="card">
            <h2>
              <a [routerLink]="['/projects', project.id, 'chat']">
                {{ project.name }}
              </a>
            </h2>
            <p class="slug">{{ project.slug }}</p>
            <p class="description">
              {{ project.description || "No description yet." }}
            </p>
            <div class="row">
              <span class="spacer"></span>
              <a
                class="df-btn-quiet"
                [routerLink]="['/projects', project.id, 'chat']"
              >
                Ask questions
              </a>
            </div>
          </article>
        }
      </div>
    }
  `,
  styles: [RAG_STYLES],
})
export class ChatHubComponent {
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
      this.error.set(problemMessage(caught, "Could not load projects."));
    } finally {
      this.loading.set(false);
    }
  }
}
