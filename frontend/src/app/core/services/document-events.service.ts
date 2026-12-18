import { DestroyRef, Injectable, inject } from '@angular/core';

import { AuthService } from '@core/services/auth.service';
import { environment } from '@env/environment';
import { DocumentStatusEvent } from '@models/document.models';

/**
 * Live processing status over server-sent events.
 *
 * `EventSource` cannot set an `Authorization` header, so the access token
 * goes in the query string. That is a real cost — query strings reach
 * access logs — and it is why the backend accepts it on this one route and
 * nowhere else. The token is the short-lived access token, never the
 * refresh token.
 *
 * Under zoneless change detection the callback writes a signal, which
 * schedules change detection on its own; no `zone.run()` wrapper is needed
 * or wanted here.
 */
@Injectable({ providedIn: 'root' })
export class DocumentEventsService {
  private readonly auth = inject(AuthService);

  /**
   * Watch one document until it settles.
   *
   * Returns a function that closes the stream. Callers should register it
   * with `DestroyRef`; {@link watchUntilDestroyed} does that for them.
   */
  watch(
    documentId: string,
    onEvent: (event: DocumentStatusEvent) => void,
  ): () => void {
    const token = this.auth.token();
    if (!token) {
      // Nothing to subscribe with. The caller's initial load already showed
      // the current state, so silence here is better than an error toast.
      return () => undefined;
    }

    const url =
      `${environment.apiBaseUrl}/api/v1/documents/${documentId}/events` +
      `?access_token=${encodeURIComponent(token)}`;
    const source = new EventSource(url);

    source.addEventListener('status', (event) => {
      try {
        onEvent(JSON.parse((event as MessageEvent<string>).data));
      } catch {
        // A frame we cannot parse is not worth interrupting the user over;
        // the next poll or reload will show the truth.
      }
    });

    // The browser retries automatically on a dropped connection. An error
    // after the document has settled is just the server closing the stream,
    // so this closes rather than reconnecting forever.
    source.addEventListener('error', () => source.close());

    return () => source.close();
  }

  /** `watch`, cleaned up when the calling component is destroyed. */
  watchUntilDestroyed(
    documentId: string,
    onEvent: (event: DocumentStatusEvent) => void,
    destroyRef: DestroyRef = inject(DestroyRef),
  ): () => void {
    const close = this.watch(documentId, onEvent);
    destroyRef.onDestroy(close);
    return close;
  }
}
