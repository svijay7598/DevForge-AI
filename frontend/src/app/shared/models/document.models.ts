/** Mirrors backend/app/schemas/document.py. */

export type DocumentStatus = 'pending' | 'processing' | 'ready' | 'failed';
export type DocumentKind =
  | 'brd'
  | 'srs'
  | 'frd'
  | 'api_spec'
  | 'db_spec'
  | 'other';

/**
 * How far a page number can be trusted.
 *
 * Not cosmetic: every citation from Phase 4 onwards inherits this. A PDF
 * page number is the page a reader sees; a DOCX one is derived from the
 * author's explicit breaks and may not match what Word renders. See
 * docs/adr/0009.
 */
export type PaginationFidelity = 'exact' | 'approximate' | 'none';

export type ProcessingJobStatus =
  | 'queued'
  | 'running'
  | 'succeeded'
  | 'failed';

export const DOCUMENT_KINDS: readonly DocumentKind[] = [
  'brd',
  'srs',
  'frd',
  'api_spec',
  'db_spec',
  'other',
];

export const DOCUMENT_KIND_LABELS: Readonly<Record<DocumentKind, string>> = {
  brd: 'Business requirements',
  srs: 'Software requirements',
  frd: 'Functional requirements',
  api_spec: 'API specification',
  db_spec: 'Database specification',
  other: 'Other',
};

/** Must stay in step with app/utils/file_types.py. */
export const ACCEPTED_EXTENSIONS = '.pdf,.docx,.md,.markdown,.txt,.text';

export interface ProcessingJob {
  readonly id: string;
  readonly status: ProcessingJobStatus;
  readonly attempt: number;
  readonly error_message: string | null;
  readonly started_at: string | null;
  readonly finished_at: string | null;
  readonly created_at: string;
}

export type IndexingStatus =
  | 'pending'
  | 'chunking'
  | 'embedding'
  | 'indexed'
  | 'failed';

export interface DocumentSummary {
  readonly id: string;
  readonly project_id: string;
  readonly filename: string;
  readonly content_type: string;
  readonly kind: DocumentKind;
  readonly status: DocumentStatus;
  /**
   * Where the document sits in the embedding pipeline. Separate from
   * `status`: a document can extract cleanly and still never be indexed.
   */
  readonly indexing_status: IndexingStatus;
  /** True when nothing will move this document on unless it is asked again. */
  readonly indexing_stalled: boolean;
  readonly size_bytes: number;
  readonly page_count: number | null;
  readonly pagination_fidelity: PaginationFidelity | null;
  readonly has_text_layer: boolean | null;
  readonly error_message: string | null;
  readonly created_at: string;
  readonly updated_at: string;
}

export interface DocumentDetail extends DocumentSummary {
  readonly organization_id: string;
  readonly checksum: string;
  readonly character_count: number | null;
  readonly uploaded_by_id: string | null;
  readonly processed_at: string | null;
  /**
   * Title/author as reported by the file itself. Uploader-controlled, so it
   * is rendered as text and never interpreted.
   */
  readonly doc_metadata: Readonly<Record<string, string>>;
  readonly jobs: readonly ProcessingJob[];
}

export interface DocumentPage {
  readonly page_number: number;
  readonly text: string;
  readonly character_count: number;
}

export interface DocumentPagesResponse {
  readonly document_id: string;
  readonly pagination_fidelity: PaginationFidelity | null;
  readonly total_pages: number;
  readonly items: readonly DocumentPage[];
  readonly limit: number;
  readonly offset: number;
}

export interface DocumentListResponse {
  readonly items: readonly DocumentSummary[];
  readonly total: number;
  readonly limit: number;
  readonly offset: number;
}

export interface DocumentListQuery {
  readonly status?: DocumentStatus | null;
  readonly kind?: DocumentKind | null;
  readonly search?: string | null;
  readonly limit?: number;
  readonly offset?: number;
}

export interface DocumentStats {
  readonly total_documents: number;
  readonly pending: number;
  readonly processing: number;
  readonly ready: number;
  readonly failed: number;
}

export interface DocumentStatusEvent {
  readonly document_id: string;
  readonly status: DocumentStatus;
  readonly page_count: number | null;
  /**
   * Travels with the page count on purpose. Patching a row from an event
   * without it would leave a PDF's three real pages labelled "3 sections".
   */
  readonly pagination_fidelity: PaginationFidelity | null;
  readonly has_text_layer: boolean | null;
  readonly error_message: string | null;
}

/** Human-readable size. Keeps the formatting out of three templates. */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  const units = ['KB', 'MB', 'GB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`;
}

/**
 * How to caption a page number in the UI.
 *
 * The hedge has to reach the reader. An approximate number rendered as a
 * bare "Page 3" is a claim the system cannot support.
 */
export function pageLabel(
  pageNumber: number,
  fidelity: PaginationFidelity | null,
): string {
  switch (fidelity) {
    case 'exact':
      return `Page ${pageNumber}`;
    case 'approximate':
      return `Page ~${pageNumber}`;
    default:
      return `Section ${pageNumber}`;
  }
}

export function fidelityNote(fidelity: PaginationFidelity | null): string {
  switch (fidelity) {
    case 'exact':
      return 'Page numbers match the pages in a viewer.';
    case 'approximate':
      return (
        'Page numbers come from the author\u2019s explicit page breaks. ' +
        'Word may paginate this differently.'
      );
    default:
      return 'This format has no pages; the numbers are section indexes.';
  }
}
