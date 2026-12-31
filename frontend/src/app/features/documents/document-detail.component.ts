import { DatePipe } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  signal,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { firstValueFrom } from 'rxjs';

import { DocumentsApi } from '@core/api/documents.api';
import { AuthService } from '@core/services/auth.service';
import { DocumentEventsService } from '@core/services/document-events.service';
import { NotificationService } from '@core/services/notification.service';
import {
  DOCUMENT_KIND_LABELS,
  DocumentDetail,
  DocumentKind,
  DocumentPage,
  DocumentStatus,
  PaginationFidelity,
  fidelityNote,
  formatBytes,
  pageLabel,
} from '@models/document.models';
import { StatusBadgeComponent } from '@shared/ui/status-badge.component';
import { problemMessage } from '@shared/utils/problem-detail';
import { DOCUMENT_STYLES } from './document.styles';

const PAGE_WINDOW = 25;

@Component({
  selector: 'df-document-detail',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, DatePipe, StatusBadgeComponent],
  template: `
    @if (loading()) {
      <p class="state" role="status">Loading document…</p>
    } @else if (error(); as message) {
      <div class="state" role="alert">
        <h2>Could not load this document</h2>
        <p>{{ message }}</p>
      </div>
    } @else if (document(); as item) {
      <div class="page-head">
        <div>
          <h1>{{ item.filename }}</h1>
          <p>
            {{ kindLabel(item.kind) }} · {{ size(item.size_bytes) }} ·
            uploaded {{ item.created_at | date: 'medium' }}
          </p>
        </div>
        <div class="spacer"></div>
        <a class="df-btn-quiet" [routerLink]="['/projects', item.project_id, 'documents']">
          All documents
        </a>
        <button
          type="button"
          class="df-btn-quiet"
          [disabled]="downloading()"
          (click)="download(item)"
        >
          {{ downloading() ? 'Preparing…' : 'Download' }}
        </button>
        <!--
          Gated on item.status === 'failed' until it turned out that stranded
          documents are usually status READY: they extracted perfectly and
          then were never indexed, so the one control that could rescue them
          was the one the template refused to draw.
        -->
        @if (canUpload() && (item.status === 'failed' || item.indexing_stalled)) {
          <button
            type="button"
            class="df-btn-quiet"
            [disabled]="retrying()"
            (click)="retry(item)"
          >
            {{ retrying() ? 'Retrying…' : retryLabel(item) }}
          </button>
        }
        @if (canDelete()) {
          <button
            type="button"
            class="df-btn-quiet df-btn-danger"
            [disabled]="deleting()"
            (click)="confirmDelete(item)"
          >
            {{ deleting() ? 'Deleting…' : 'Delete' }}
          </button>
        }
      </div>

      @if (item.status === 'failed' && item.error_message) {
        <div class="banner danger" role="alert">
          <strong>Extraction failed.</strong> {{ item.error_message }}
        </div>
      } @else if (item.has_text_layer === false && item.error_message) {
        <div class="banner" role="status">
          <strong>No selectable text.</strong> {{ item.error_message }}
        </div>
      } @else if (item.status !== 'ready') {
        <div class="banner" role="status">
          <strong>Processing.</strong> The text is being extracted; this page
          updates itself when it finishes.
        </div>
      }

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
          <!--
            Extraction and indexing are reported separately because they
            genuinely differ. A document can read READY here and still be
            invisible to every question, which is the state that used to
            have no explanation anywhere in the UI.
          -->
          <dt>Searchable</dt>
          <dd>
            <df-status-badge
              [status]="indexBadge(item)"
              [label]="indexLabel(item)"
            />
            @if (item.indexing_stalled) {
              <span class="hint">
                Extracted, but never added to the search index — it will not
                start on its own.
              </span>
            }
          </dd>
          <dt>Classification</dt>
          <dd>
            @if (canUpload()) {
              <select
                (change)="onKindChange($event)"
                [disabled]="savingKind()"
                aria-label="Document classification"
              >
                <!-- Marked on the option; see the note in the list screen. -->
                @for (option of kinds; track option) {
                  <option [value]="option" [selected]="option === item.kind">
                    {{ kindLabel(option) }}
                  </option>
                }
              </select>
            } @else {
              {{ kindLabel(item.kind) }}
            }
          </dd>
          <dt>Detected type</dt>
          <dd><code>{{ item.content_type }}</code></dd>
          <dt>Checksum</dt>
          <dd><code>{{ item.checksum }}</code></dd>
          <dt>Extracted</dt>
          <dd>
            {{ item.character_count ?? 0 }} characters across
            {{ item.page_count ?? 0 }}
            {{ item.pagination_fidelity === 'none' ? 'sections' : 'pages' }}
          </dd>
        </dl>
      </section>

      @if (item.status === 'ready') {
        <section>
          <h2>Extracted text</h2>
          <p class="fidelity" [attr.data-fidelity]="item.pagination_fidelity">
            {{ fidelityExplanation(item.pagination_fidelity) }}
          </p>

          @if (pages().length === 0) {
            <p class="state">This document produced no text.</p>
          } @else {
            @for (page of pages(); track page.page_number) {
              <article class="page">
                <header>
                  <span>{{ label(page.page_number, item.pagination_fidelity) }}</span>
                  <span class="spacer"></span>
                  <span>{{ page.character_count }} characters</span>
                </header>
                @if (page.text.trim().length === 0) {
                  <p class="empty">
                    This page has no text. It is kept so the numbering of
                    every later page stays correct.
                  </p>
                } @else {
                  <pre>{{ page.text }}</pre>
                }
              </article>
            }

            <div class="pager">
              <span>
                Showing {{ pageOffset() + 1 }}–{{ pageOffset() + pages().length }}
                of {{ totalPages() }}
              </span>
              <span class="spacer"></span>
              <button
                type="button"
                class="df-btn-quiet"
                [disabled]="pageOffset() === 0"
                (click)="previousPages()"
              >
                Previous
              </button>
              <button
                type="button"
                class="df-btn-quiet"
                [disabled]="pageOffset() + pages().length >= totalPages()"
                (click)="nextPages()"
              >
                Next
              </button>
            </div>
          }
        </section>
      }

      <section>
        <h2>Processing history</h2>
        <table>
          <thead>
            <tr>
              <th scope="col">Attempt</th>
              <th scope="col">Status</th>
              <th scope="col">Started</th>
              <th scope="col">Finished</th>
              <th scope="col">Error</th>
            </tr>
          </thead>
          <tbody>
            @for (job of item.jobs; track job.id) {
              <tr>
                <td>{{ job.attempt }}</td>
                <td>{{ job.status }}</td>
                <td>{{ job.started_at ? (job.started_at | date: 'short') : '—' }}</td>
                <td>{{ job.finished_at ? (job.finished_at | date: 'short') : '—' }}</td>
                <td>{{ job.error_message ?? '—' }}</td>
              </tr>
            }
          </tbody>
        </table>
      </section>
    }
  `,
  styles: [DOCUMENT_STYLES],
})
export class DocumentDetailComponent {
  private readonly api = inject(DocumentsApi);
  private readonly auth = inject(AuthService);
  private readonly events = inject(DocumentEventsService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly router = inject(Router);
  private readonly notifications = inject(NotificationService);

  readonly id = input.required<string>();

  protected readonly kinds = Object.keys(
    DOCUMENT_KIND_LABELS,
  ) as readonly DocumentKind[];

  protected readonly document = signal<DocumentDetail | null>(null);
  protected readonly pages = signal<readonly DocumentPage[]>([]);
  protected readonly totalPages = signal(0);
  protected readonly pageOffset = signal(0);
  protected readonly loading = signal(true);
  protected readonly downloading = signal(false);
  protected readonly deleting = signal(false);
  protected readonly retrying = signal(false);
  protected readonly savingKind = signal(false);
  protected readonly error = signal<string | null>(null);

  private closeStream: (() => void) | null = null;

  protected readonly canUpload = computed(() =>
    this.auth.can('document:upload'),
  );
  protected readonly canDelete = computed(() =>
    this.auth.can('document:delete'),
  );

  constructor() {
    // Route inputs are bound after construction; reading id() here directly
    // would throw for a required input.
    effect(() => {
      void this.load(this.id());
    });
    effect(() => {
      const documentId = this.id();
      const offset = this.pageOffset();
      void this.loadPages(documentId, offset);
    });
    this.destroyRef.onDestroy(() => this.closeStream?.());
  }

  protected size(bytes: number): string {
    return formatBytes(bytes);
  }

  protected kindLabel(kind: DocumentKind): string {
    return DOCUMENT_KIND_LABELS[kind];
  }

  protected label(
    pageNumber: number,
    fidelity: PaginationFidelity | null,
  ): string {
    return pageLabel(pageNumber, fidelity);
  }

  protected fidelityExplanation(fidelity: PaginationFidelity | null): string {
    return fidelityNote(fidelity);
  }

  protected badgeStatus(status: DocumentStatus): 'ok' | 'degraded' | 'down' {
    if (status === 'ready') return 'ok';
    if (status === 'failed') return 'down';
    return 'degraded';
  }

  protected previousPages(): void {
    this.pageOffset.update((value) => Math.max(0, value - PAGE_WINDOW));
  }

  protected nextPages(): void {
    this.pageOffset.update((value) => value + PAGE_WINDOW);
  }

  protected async onKindChange(event: Event): Promise<void> {
    const kind = (event.target as HTMLSelectElement).value as DocumentKind;
    this.savingKind.set(true);
    try {
      this.document.set(
        await firstValueFrom(this.api.updateKind(this.id(), kind)),
      );
      this.notifications.success('Classification updated.');
    } catch (caught) {
      this.notifications.error(
        problemMessage(caught, 'Could not change the classification.'),
      );
    } finally {
      this.savingKind.set(false);
    }
  }

  protected async download(item: DocumentDetail): Promise<void> {
    this.downloading.set(true);
    try {
      const blob = await firstValueFrom(this.api.download(item.id));
      // An <a href> would 401: the file is served from an authorised route,
      // not statically, so the bytes have to come through HttpClient first.
      const url = URL.createObjectURL(blob);
      const anchor = globalThis.document.createElement('a');
      anchor.href = url;
      anchor.download = item.filename;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (caught) {
      this.notifications.error(
        problemMessage(caught, 'Could not download the file.'),
      );
    } finally {
      this.downloading.set(false);
    }
  }

  protected indexBadge(item: DocumentDetail): 'ok' | 'degraded' | 'down' {
    if (item.indexing_status === 'indexed') return 'ok';
    if (item.indexing_status === 'failed') return 'down';
    return 'degraded';
  }

  protected indexLabel(item: DocumentDetail): string {
    if (item.indexing_status === 'indexed') return 'indexed';
    if (item.indexing_status === 'failed') return 'indexing failed';
    return item.indexing_stalled ? 'not indexed' : 'indexing';
  }

  /** "Retry extraction" is a lie for a document that extracted cleanly. */
  protected retryLabel(item: DocumentDetail): string {
    return item.status === 'failed' ? 'Retry extraction' : 'Index this document';
  }

  protected async retry(item: DocumentDetail): Promise<void> {
    this.retrying.set(true);
    try {
      await firstValueFrom(this.api.reprocess(item.id));
      this.notifications.success(
        item.status === 'failed'
          ? 'Extraction queued again.'
          : 'Queued for indexing. It will become searchable shortly.',
      );
      await this.load(item.id);
    } catch (caught) {
      this.notifications.error(
        problemMessage(caught, 'Could not queue another attempt.'),
      );
    } finally {
      this.retrying.set(false);
    }
  }

  protected async confirmDelete(item: DocumentDetail): Promise<void> {
    const confirmed = confirm(
      `Delete "${item.filename}"? The stored file is removed permanently ` +
        'and its extracted text goes with it.',
    );
    if (!confirmed) {
      return;
    }
    this.deleting.set(true);
    try {
      await firstValueFrom(this.api.remove(item.id));
      this.notifications.success(`Deleted ${item.filename}.`);
      await this.router.navigate(['/projects', item.project_id, 'documents']);
    } catch (caught) {
      this.notifications.error(
        problemMessage(caught, 'Could not delete the document.'),
      );
    } finally {
      this.deleting.set(false);
    }
  }

  private async load(documentId: string): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const detail = await firstValueFrom(this.api.get(documentId));
      this.document.set(detail);
      this.watchIfInFlight(detail);
    } catch (caught) {
      this.error.set(problemMessage(caught, 'Could not load the document.'));
    } finally {
      this.loading.set(false);
    }
  }

  private async loadPages(documentId: string, offset: number): Promise<void> {
    try {
      const response = await firstValueFrom(
        this.api.pages(documentId, PAGE_WINDOW, offset),
      );
      this.pages.set(response.items);
      this.totalPages.set(response.total_pages);
    } catch {
      // Pages are secondary: the document header, status and history are
      // still worth showing, and the banner already explains an unready
      // document. A second error toast here would be noise.
      this.pages.set([]);
    }
  }

  private watchIfInFlight(detail: DocumentDetail): void {
    this.closeStream?.();
    this.closeStream = null;
    if (detail.status !== 'pending' && detail.status !== 'processing') {
      return;
    }
    this.closeStream = this.events.watch(detail.id, (event) => {
      if (event.status === 'ready' || event.status === 'failed') {
        // Re-read rather than patch: the finished document has pages, a
        // character count and a job record that the event does not carry.
        void this.load(detail.id);
        void this.loadPages(detail.id, this.pageOffset());
      }
    });
  }
}
