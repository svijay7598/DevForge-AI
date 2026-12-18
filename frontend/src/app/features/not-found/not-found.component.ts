import { ChangeDetectionStrategy, Component } from '@angular/core';
import { RouterLink } from '@angular/router';

@Component({
  selector: 'df-not-found',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink],
  template: `
    <section class="df-card wrap">
      <h1>Page not found</h1>
      <p class="df-muted">
        That route does not exist yet. Modules arrive phase by phase — the
        sidebar shows which phase delivers each one.
      </p>
      <a class="df-btn df-btn--primary" routerLink="/dashboard">
        Back to dashboard
      </a>
    </section>
  `,
  styles: [
    `
      .wrap {
        max-width: 520px;
        display: flex;
        flex-direction: column;
        gap: 0.85rem;
        align-items: flex-start;
      }
    `,
  ],
})
export class NotFoundComponent {}
