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
import { RouterLink } from '@angular/router';
import { firstValueFrom } from 'rxjs';

import { DocumentsApi } from '@core/api/documents.api';
import { AuthService } from '@core/services/auth.service';
import { DocumentEventsService } from '@core/services/document-events.service';
import { NotificationService } from '@core/services/notification.service';
import {
  ACCEPTED_EXTENSIONS,
  DOCUMENT_KINDS,
  DOCUMENT_KIND_LABELS,
  DocumentKind,
  DocumentStats,
  DocumentStatus,
  DocumentSummary,
  formatBytes,
} from '@models/document.models';
import { StatusBadgeComponent } from '@shared/ui/status-badge.component';
import { problemMessage } from '@shared/utils/problem-detail';
import { DOCUMENT_STYLES } from './document.styles';

const PAGE_SIZE = 25;
/** How many in-flight documents get a live stream at once. */
const MAX_LIVE_STREAMS = 5;

@Component({
  selector: 'df-document-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, DatePipe, StatusBadgeComponent],
  template: `
    <div class="page-head">
      <div>
        <h1>Documents</h1>
        <p>
          Business requirements, specifications and supporting material for
          this project.
        </p>
      </div>
      <div class="spacer"></div>
      <a class="df-btn-quiet" [routerLink]="['/projects', id()]">
        Back to project
      </a>
    </div>

    @if (stats(); as counters) {
      <div class="counters">
        <div class="counter">
          <div class="value">{{ counters.total_documents }}</div>
          <div class="label">Total</div>
        </div>
        <div class="counter">
          <div class="value">{{ counters.ready }}</div>
          <div class="label">Ready</div>
        </div>
        <div class="counter">
          <div class="value">{{ counters.pending + counters.processing }}</div>
          <div class="label">In progress</div>
        </div>
        <div class="counter">
          <div class="value">{{ counters.failed }}</div>
          <div class="label">Failed</div>
        </div>
      </div>
    }

    @if (canUpload()) {
      <div
        class="dropzone"
        [attr.data-active]="dragging()"
        (dragover)="onDragOver($event)"
        (dragleave)="onDragLeave($event)"
        (drop)="onDrop($event)"
      >
        <p><strong>Drop a document here</strong> or choose a file.</p>
        <p class="formats">PDF, Word (.docx), Markdown or plain text.</p>
        <div class="upload-row">
          <label for="kind">Classify as</label>
          <select
            id="kind"
            (change)="onKindChange($event)"
            [disabled]="uploading()"
          >
            <!--
              Selection is marked on the option, not with [value] on the
              select. A select's value property is assigned before @for has
              created its options, so the binding is silently dropped and the
              control shows the first option while the signal says something
              else — a dropdown that disagrees with what gets uploaded.
            -->
            @for (option of kinds; track option) {
              <option [value]="option" [selected]="option === kind()">
                {{ kindLabel(option) }}
              </option>
            }
          </select>
          <button
            type="button"
            class="df-btn-primary"
            [disabled]="uploading()"
            (click)="picker.click()"
          >
            {{ uploading() ? 'Uploading…' : 'Choose file' }}
          </button>
        </div>
        <input
          #picker
          type="file"
          [accept]="acceptedExtensions"
          (change)="onFileChosen($event)"
        />
      </div>
    }

    <div class="toolbar" style="margin-top: 1.1rem">
      <input
        type="search"
        placeholder="Search filenames"
        [value]="search()"
        (input)="onSearch($event)"
        aria-label="Search documents"
      />
      <select
        [value]="statusFilter() ?? ''"
        (change)="onStatusFilter($event)"
        aria-label="Filter by status"
      >
        <option value="">All statuses</option>
        <option value="pending">Pending</option>
        <option value="processing">Processing</option>
        <option value="ready">Ready</option>
        <option value="failed">Failed</option>
      </select>
    </div>

    @if (loading()) {
      <p class="state" role="status">Loading documents…</p>
    } @else if (error(); as message) {
      <div class="state" role="alert">
        <h2>Could not load documents</h2>
        <p>{{ message }}</p>
        <button type="button" class="df-btn-quiet" (click)="reload()">
          Try again
        </button>
      </div>
    } @else if (items().length === 0) {
      <div class="state">
        <h2>No documents yet</h2>
        <p>
          Upload a BRD, SRS or FRD to give the requirement agents something to
          work from.
        </p>
      </div>
    } @else {
      <table>
        <thead>
          <tr>
            <th scope="col">Name</th>
            <th scope="col">Type</th>
            <th scope="col">Status</th>
            <th scope="col">Pages</th>
            <th scope="col" class="numeric">Size</th>
            <th scope="col">Uploaded</th>
          </tr>
        </thead>
        <tbody>
          @for (item of items(); track item.id) {
            <tr>
              <td>
                <a [routerLink]="['/documents', item.id]">{{ item.filename }}</a>
              </td>
              <td>{{ kindLabel(item.kind) }}</td>
              <td>
                <df-status-badge
                  [status]="badgeStatus(item)"
                  [label]="statusLabel(item)"
                />
              </td>
              <td>{{ pageSummary(item) }}</td>
              <td class="numeric">{{ size(item.size_bytes) }}</td>
              <td>{{ item.created_at | date: 'short' }}</td>
            </tr>
          }
        </tbody>
      </table>

      <div class="pager">
        <span>
          Showing {{ offset() + 1 }}–{{ offset() + items().length }} of
          {{ total() }}
        </span>
        <span class="spacer"></span>
        <button
          type="button"
          class="df-btn-quiet"
          [disabled]="offset() === 0"
          (click)="previous()"
        >
          Previous
        </button>
        <button
          type="button"
          class="df-btn-quiet"
          [disabled]="offset() + items().length >= total()"
          (click)="next()"
        >
          Next
        </button>
      </div>
    }
  `,
  styles: [DOCUMENT_STYLES],
})
export class DocumentListComponent {
  private readonly api = inject(DocumentsApi);
  private readonly auth = inject(AuthService);
  private readonly events = inject(DocumentEventsService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly notifications = inject(NotificationService);

  /** Project id, bound from the route. */
  readonly id = input.required<string>();

  protected readonly acceptedExtensions = ACCEPTED_EXTENSIONS;
  protected readonly kinds = DOCUMENT_KINDS;

  protected readonly items = signal<readonly DocumentSummary[]>([]);
  protected readonly stats = signal<DocumentStats | null>(null);
  protected readonly total = signal(0);
  protected readonly offset = signal(0);
  protected readonly loading = signal(true);
  protected readonly uploading = signal(false);
  protected readonly dragging = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly search = signal('');
  protected readonly statusFilter = signal<DocumentStatus | null>(null);
  protected readonly kind = signal<DocumentKind>('other');

  private readonly closers = new Map<string, () => void>();

  protected readonly canUpload = computed(() =>
    this.auth.can('document:upload'),
  );

  constructor() {
    // Route inputs are bound after construction, so this must not read id()
    // from the constructor body. The effect also re-runs when the filters
    // change, which is what makes the toolbar live.
    effect(() => {
      const projectId = this.id();
      const query = {
        search: this.search(),
        status: this.statusFilter(),
        limit: PAGE_SIZE,
        offset: this.offset(),
      };
      void this.load(projectId, query);
    });

    this.destroyRef.onDestroy(() => this.closeAllStreams());
  }

  protected size(bytes: number): string {
    return formatBytes(bytes);
  }

  protected kindLabel(kind: DocumentKind): string {
    return DOCUMENT_KIND_LABELS[kind];
  }

  protected badgeStatus(item: DocumentSummary): 'ok' | 'degraded' | 'down' {
    if (item.status === 'failed') return 'down';
    // A stranded document is READY and would otherwise show a green "ready"
    // while the chat cannot see it at all -- the exact contradiction that
    // sent someone to the documents list looking for an explanation.
    if (item.indexing_stalled) return 'degraded';
    if (item.status === 'ready') return 'ok';
    return 'degraded';
  }

  protected statusLabel(item: DocumentSummary): string {
    if (item.status !== 'failed' && item.indexing_stalled) return 'not indexed';
    return item.status;
  }

  /** Pages, with the fidelity hedge where one is owed. */
  protected pageSummary(item: DocumentSummary): string {
    if (item.page_count === null) {
      return '—';
    }
    const suffix = item.page_count === 1 ? '' : 's';
    switch (item.pagination_fidelity) {
      case 'exact':
        return `${item.page_count} page${suffix}`;
      case 'approximate':
        return `~${item.page_count} page${suffix}`;
      default:
        return `${item.page_count} section${suffix}`;
    }
  }

  protected onSearch(event: Event): void {
    this.offset.set(0);
    this.search.set((event.target as HTMLInputElement).value);
  }

  protected onStatusFilter(event: Event): void {
    const value = (event.target as HTMLSelectElement).value;
    this.offset.set(0);
    this.statusFilter.set(value ? (value as DocumentStatus) : null);
  }

  protected onKindChange(event: Event): void {
    this.kind.set((event.target as HTMLSelectElement).value as DocumentKind);
  }

  protected previous(): void {
    this.offset.update((value) => Math.max(0, value - PAGE_SIZE));
  }

  protected next(): void {
    this.offset.update((value) => value + PAGE_SIZE);
  }

  protected reload(): void {
    void this.load(this.id(), {
      search: this.search(),
      status: this.statusFilter(),
      limit: PAGE_SIZE,
      offset: this.offset(),
    });
  }

  // ------------------------------------------------------------------ upload
  protected onDragOver(event: DragEvent): void {
    event.preventDefault();
    this.dragging.set(true);
  }

  protected onDragLeave(event: DragEvent): void {
    event.preventDefault();
    this.dragging.set(false);
  }

  protected onDrop(event: DragEvent): void {
    event.preventDefault();
    this.dragging.set(false);
    const file = event.dataTransfer?.files?.[0];
    if (file) {
      void this.upload(file);
    }
  }

  protected onFileChosen(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (file) {
      void this.upload(file);
    }
    // Clear it, or choosing the same file twice fires no change event.
    input.value = '';
  }

  private async upload(file: File): Promise<void> {
    this.uploading.set(true);
    try {
      const created = await firstValueFrom(
        this.api.upload(this.id(), file, this.kind()),
      );
      this.notifications.success(
        `Uploaded ${created.filename}. Extracting its text now.`,
      );
      this.reload();
    } catch (caught) {
      // The API's problem detail already names the reason — wrong type,
      // too large, duplicate — in words a user can act on.
      this.notifications.error(
        problemMessage(caught, 'Could not upload that file.'),
      );
    } finally {
      this.uploading.set(false);
    }
  }

  // ------------------------------------------------------------------- data
  private async load(
    projectId: string,
    query: {
      search: string;
      status: DocumentStatus | null;
      limit: number;
      offset: number;
    },
  ): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const [listing, counters] = await Promise.all([
        firstValueFrom(this.api.list(projectId, query)),
        firstValueFrom(this.api.stats(projectId)),
      ]);
      this.items.set(listing.items);
      this.total.set(listing.total);
      this.stats.set(counters);
      this.subscribeToInFlight();
    } catch (caught) {
      this.error.set(problemMessage(caught, 'Could not load documents.'));
    } finally {
      this.loading.set(false);
    }
  }

  /**
   * Open a status stream for anything still being processed.
   *
   * Bounded, because a project with two hundred queued uploads should not
   * open two hundred connections. The rest are picked up on the next load.
   */
  private subscribeToInFlight(): void {
    const inFlight = this.items()
      .filter((item) => item.status === 'pending' || item.status === 'processing')
      .slice(0, MAX_LIVE_STREAMS);

    const wanted = new Set(inFlight.map((item) => item.id));
    for (const [documentId, close] of this.closers) {
      if (!wanted.has(documentId)) {
        close();
        this.closers.delete(documentId);
      }
    }

    for (const item of inFlight) {
      if (this.closers.has(item.id)) {
        continue;
      }
      this.closers.set(
        item.id,
        this.events.watch(item.id, (event) => {
          this.items.update((current) =>
            current.map((row) =>
              row.id === event.document_id
                ? {
                    ...row,
                    status: event.status,
                    page_count: event.page_count,
                    pagination_fidelity: event.pagination_fidelity,
                    has_text_layer: event.has_text_layer,
                    error_message: event.error_message,
                  }
                : row,
            ),
          );
          if (event.status === 'ready' || event.status === 'failed') {
            this.closers.get(event.document_id)?.();
            this.closers.delete(event.document_id);
            // The counters were computed when the list loaded, so without
            // this a settled document sits in the table as "Ready" while
            // the tile above still counts it as in progress.
            void this.refreshStats();
          }
        }),
      );
    }
  }

  private async refreshStats(): Promise<void> {
    try {
      this.stats.set(await firstValueFrom(this.api.stats(this.id())));
    } catch {
      // Counters are decoration. A failure here must not displace the
      // table, which carries the information that matters.
    }
  }

  private closeAllStreams(): void {
    for (const close of this.closers.values()) {
      close();
    }
    this.closers.clear();
  }
}
