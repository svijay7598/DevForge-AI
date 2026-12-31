import {
  ChangeDetectionStrategy,
  Component,
  effect,
  inject,
  input,
  signal,
} from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { firstValueFrom } from 'rxjs';

import { ProjectsApi } from '@core/api/projects.api';
import { NotificationService } from '@core/services/notification.service';
import {
  PROJECT_STATUSES,
  ProjectStatus,
  ProjectUpdateRequest,
} from '@models/project.models';
import { problemMessage } from '@shared/utils/problem-detail';
import { PROJECT_STYLES } from './project.styles';

const SLUG_PATTERN = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;

/**
 * Create and edit, in one component.
 *
 * The two forms differ by exactly one field — `slug`, which is settable at
 * creation and immutable afterwards, because changing it would break every
 * URL and stored reference. Splitting them into two components would
 * duplicate the rest for that one difference.
 */
@Component({
  selector: 'df-project-form',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ReactiveFormsModule, RouterLink],
  template: `
    <div class="page-head">
      <div>
        <h1>{{ isEdit() ? 'Edit project' : 'New project' }}</h1>
        <p>
          {{
            isEdit()
              ? 'Changes apply immediately.'
              : 'A project groups the documents, requirements and generated code for one piece of work.'
          }}
        </p>
      </div>
    </div>

    @if (loading()) {
      <p class="state" role="status">Loading…</p>
    } @else {
      @if (errorMessage(); as message) {
        <div class="form-error" role="alert">{{ message }}</div>
      }

      <form class="form" [formGroup]="form" (ngSubmit)="submit()" novalidate>
        <div class="field">
          <label for="name">Name</label>
          <input id="name" type="text" formControlName="name" />
          @if (isInvalid('name')) {
            <span class="field-error">A name is required.</span>
          }
        </div>

        @if (!isEdit()) {
          <div class="field">
            <label for="slug">Slug (optional)</label>
            <input id="slug" type="text" formControlName="slug" />
            <span class="hint">
              Lowercase words joined by single hyphens. Derived from the name
              if you leave it blank. Cannot be changed later.
            </span>
            @if (isInvalid('slug')) {
              <span class="field-error">
                Use lowercase letters, numbers and single hyphens.
              </span>
            }
          </div>
        }

        <div class="field">
          <label for="description">Description</label>
          <textarea id="description" formControlName="description"></textarea>
        </div>

        <div class="field">
          <label for="status">Status</label>
          <select id="status" formControlName="status">
            @for (option of statuses; track option) {
              <option [value]="option">{{ option }}</option>
            }
          </select>
        </div>

        <div class="form-actions">
          <button type="submit" class="df-btn-primary" [disabled]="saving()">
            {{ saving() ? 'Saving…' : isEdit() ? 'Save changes' : 'Create project' }}
          </button>
          <a class="df-btn-quiet" [routerLink]="cancelLink()">Cancel</a>
        </div>
      </form>
    }
  `,
  styles: [PROJECT_STYLES],
})
export class ProjectFormComponent {
  private readonly fb = inject(FormBuilder);
  private readonly api = inject(ProjectsApi);
  private readonly router = inject(Router);
  private readonly notifications = inject(NotificationService);

  /** Bound from the route via withComponentInputBinding(); absent on create. */
  readonly id = input<string | undefined>(undefined);

  protected readonly statuses = PROJECT_STATUSES;
  protected readonly saving = signal(false);
  protected readonly loading = signal(false);
  protected readonly errorMessage = signal<string | null>(null);

  protected readonly form = this.fb.nonNullable.group({
    name: ['', [Validators.required, Validators.maxLength(200)]],
    slug: ['', [Validators.pattern(SLUG_PATTERN), Validators.maxLength(100)]],
    description: ['', [Validators.maxLength(5000)]],
    status: ['draft' as ProjectStatus, [Validators.required]],
  });

  constructor() {
    // Route inputs are bound after construction, not during it, so this has
    // to be an effect rather than a direct read. On the create route there is
    // no id and nothing to load.
    effect(() => {
      const projectId = this.id();
      if (projectId) {
        void this.loadExisting(projectId);
      }
    });
  }

  protected isEdit(): boolean {
    return this.id() !== undefined;
  }

  protected cancelLink(): string {
    const projectId = this.id();
    return projectId ? `/projects/${projectId}` : '/projects';
  }

  protected isInvalid(control: 'name' | 'slug'): boolean {
    const field = this.form.controls[control];
    return field.invalid && (field.dirty || field.touched);
  }

  private async loadExisting(projectId: string): Promise<void> {
    this.loading.set(true);
    try {
      const project = await firstValueFrom(this.api.get(projectId));
      this.form.patchValue({
        name: project.name,
        slug: project.slug,
        description: project.description ?? '',
        status: project.status,
      });
    } catch (caught) {
      this.errorMessage.set(problemMessage(caught, 'Could not load the project.'));
    } finally {
      this.loading.set(false);
    }
  }

  protected async submit(): Promise<void> {
    this.errorMessage.set(null);
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }

    const value = this.form.getRawValue();
    this.saving.set(true);
    try {
      const projectId = this.id();
      if (projectId) {
        const payload: ProjectUpdateRequest = {
          name: value.name,
          description: value.description || null,
          status: value.status,
        };
        await firstValueFrom(this.api.update(projectId, payload));
        this.notifications.success('Project updated.');
        await this.router.navigate(['/projects', projectId]);
      } else {
        const created = await firstValueFrom(
          this.api.create({
            name: value.name,
            // An empty slug field means "derive it", which the API does when
            // the key is absent — sending '' would fail its pattern check.
            ...(value.slug ? { slug: value.slug } : {}),
            description: value.description || null,
            status: value.status,
          }),
        );
        this.notifications.success(`Created ${created.name}.`);
        await this.router.navigate(['/projects', created.id]);
      }
    } catch (caught) {
      this.errorMessage.set(
        problemMessage(caught, 'Could not save the project.'),
      );
    } finally {
      this.saving.set(false);
    }
  }
}
