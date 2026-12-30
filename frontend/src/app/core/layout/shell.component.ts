import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  signal,
} from '@angular/core';
import { RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';

import { AuthService } from '@core/services/auth.service';
import { ThemeService } from '@core/services/theme.service';
import { RAG_INSPECT } from '@models/diagnostics.models';
import { REQUIREMENT_READ } from '@models/requirements.models';

interface NavItem {
  readonly path: string;
  readonly label: string;
  readonly phase: number;
  /**
   * When set, the item appears only if the server granted this permission.
   * Gating by permission rather than by phase because such an item is not
   * "not built yet" for most users — it is built and not theirs, and
   * showing it disabled would advertise a page they cannot open.
   */
  readonly permission?: string;
}

/**
 * Application shell: sidebar + topbar + routed content.
 *
 * The navigation lists the full product surface from the start, with items
 * for unbuilt modules disabled and labelled with the phase that delivers
 * them. That is deliberate: it keeps the roadmap visible without pretending
 * the features exist.
 */
@Component({
  selector: 'df-shell',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  template: `
    <div class="layout">
      <aside class="sidebar" [class.collapsed]="collapsed()">
        <div class="brand">
          <span class="mark" aria-hidden="true">DF</span>
          @if (!collapsed()) {
            <span class="brand-text">
              <strong>DevForge AI</strong>
              <small>Requirements to software</small>
            </span>
          }
        </div>

        <nav aria-label="Main">
          <ul>
            @for (item of visibleNavItems(); track item.path) {
              <li>
                @if (isAvailable(item)) {
                  <a
                    [routerLink]="item.path"
                    routerLinkActive="active"
                    [routerLinkActiveOptions]="{ exact: true }"
                  >
                    {{ item.label }}
                  </a>
                } @else {
                  <span
                    class="disabled"
                    [attr.title]="'Arrives in Phase ' + item.phase"
                  >
                    {{ item.label }}
                    <small class="phase">P{{ item.phase }}</small>
                  </span>
                }
              </li>
            }
          </ul>
        </nav>
      </aside>

      <div class="main">
        <header class="topbar">
          <button
            type="button"
            class="df-btn"
            [attr.aria-label]="collapsed() ? 'Expand sidebar' : 'Collapse sidebar'"
            (click)="toggleSidebar()"
          >
            ☰
          </button>
          <div class="spacer"></div>

          @if (auth.user(); as user) {
            <div class="account">
              <span class="who">
                <strong>{{ user.full_name }}</strong>
                @if (auth.activeOrganization(); as org) {
                  <small>{{ org.name }} · {{ org.role }}</small>
                }
              </span>
              <button
                type="button"
                class="df-btn"
                (click)="signOut()"
                [disabled]="signingOut()"
              >
                {{ signingOut() ? 'Signing out…' : 'Sign out' }}
              </button>
            </div>
          }

          <button
            type="button"
            class="df-btn"
            [attr.aria-label]="'Switch to ' + (theme.theme() === 'dark' ? 'light' : 'dark') + ' theme'"
            (click)="theme.toggle()"
          >
            {{ theme.theme() === 'dark' ? '☀' : '☾' }}
          </button>
        </header>

        <main class="content">
          <router-outlet />
        </main>
      </div>
    </div>
  `,
  styles: [
    `
      .layout { display: flex; min-height: 100vh; }
      .sidebar {
        width: 232px;
        flex-shrink: 0;
        background: var(--surface-1);
        border-right: 1px solid var(--border);
        padding: 1rem 0.75rem;
        transition: width 140ms ease;
      }
      .sidebar.collapsed { width: 68px; }
      .brand { display: flex; align-items: center; gap: 0.6rem; padding: 0 0.4rem 1.1rem; }
      .mark {
        display: grid;
        place-items: center;
        width: 32px; height: 32px;
        flex-shrink: 0;
        border-radius: 8px;
        background: var(--accent);
        color: var(--accent-contrast);
        font-weight: 700; font-size: 0.8rem;
      }
      .brand-text { display: flex; flex-direction: column; line-height: 1.25; }
      .brand-text small { color: var(--text-3); font-size: 0.72rem; }
      nav ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 2px; }
      nav a, nav .disabled {
        display: flex; align-items: center; justify-content: space-between;
        padding: 0.45rem 0.6rem;
        border-radius: 8px;
        color: var(--text-2);
        font-size: 0.875rem;
        white-space: nowrap; overflow: hidden;
      }
      nav a:hover { background: var(--surface-2); color: var(--text-1); }
      nav a.active { background: var(--surface-3); color: var(--text-1); font-weight: 600; }
      nav .disabled { color: var(--text-3); cursor: not-allowed; }
      .phase {
        font-size: 0.65rem; padding: 0.05rem 0.3rem;
        border: 1px solid var(--border); border-radius: 4px;
      }
      .main { flex: 1; display: flex; flex-direction: column; min-width: 0; }
      .topbar {
        display: flex; align-items: center; gap: 0.5rem;
        padding: 0.7rem 1.1rem;
        border-bottom: 1px solid var(--border);
        background: var(--surface-1);
      }
      .spacer { flex: 1; }
      .account { display: flex; align-items: center; gap: 0.7rem; }
      .who { display: flex; flex-direction: column; line-height: 1.2; text-align: right; }
      .who strong { font-size: 0.84rem; }
      .who small { color: var(--text-3); font-size: 0.72rem; text-transform: capitalize; }
      @media (max-width: 620px) { .who { display: none; } }
      .content { padding: 1.4rem 1.6rem; flex: 1; }
      @media (max-width: 760px) {
        .sidebar { width: 68px; }
        .brand-text, nav a span, .phase { display: none; }
      }
    `,
  ],
})
export class ShellComponent {
  protected readonly auth = inject(AuthService);
  protected readonly theme = inject(ThemeService);
  protected readonly collapsed = signal(false);

  /** Raise as each phase lands; nav items at or below this are enabled. */
  protected readonly currentPhase = 4;

  /**
   * Items the current user should see at all.
   *
   * A permission-gated item is hidden outright rather than shown disabled.
   * The disabled treatment means "not built yet", which would be a lie here
   * — it is built, and it is not theirs — and it would advertise a page
   * they cannot open.
   */
  protected readonly visibleNavItems = computed(() =>
    this.navItems.filter(
      (item) => !item.permission || this.auth.can(item.permission),
    ),
  );

  /**
   * Link, or greyed-out placeholder?
   *
   * A permission-gated item has already passed the filter above, so holding
   * the permission is what makes it available — it exists today regardless
   * of which phase the rest of the sidebar is waiting on.
   */
  protected isAvailable(item: NavItem): boolean {
    return item.permission
      ? this.auth.can(item.permission)
      : item.phase <= this.currentPhase;
  }

  protected readonly navItems: readonly NavItem[] = [
    { path: '/dashboard', label: 'Dashboard', phase: 1 },
    { path: '/projects', label: 'Projects', phase: 2 },
    { path: '/documents', label: 'Documents', phase: 3 },
    { path: '/chat', label: 'Ask Documents', phase: 4 },
    {
      path: '/rag-pipeline',
      label: 'RAG Pipeline',
      phase: 5,
      permission: RAG_INSPECT,
    },
    { path: '/agentic-rag', label: 'Agentic Retrieval', phase: 5 },
    {
      path: '/requirements',
      label: 'Requirements',
      phase: 6,
      permission: REQUIREMENT_READ,
    },
    { path: '/agents', label: 'AI Agents', phase: 7 },
    { path: '/workflows', label: 'Workflows', phase: 7 },
    { path: '/architecture', label: 'Architecture', phase: 8 },
    { path: '/database-designer', label: 'Database Designer', phase: 8 },
    { path: '/api-designer', label: 'API Designer', phase: 8 },
    { path: '/code-generator', label: 'Code Generator', phase: 9 },
    { path: '/code-review', label: 'Code Review', phase: 9 },
    { path: '/llm-configuration', label: 'LLM Configuration', phase: 10 },
    { path: '/analytics', label: 'Analytics', phase: 11 },
  ];

  protected readonly signingOut = signal(false);

  protected async signOut(): Promise<void> {
    this.signingOut.set(true);
    try {
      await this.auth.logout();
    } finally {
      this.signingOut.set(false);
    }
  }

  protected toggleSidebar(): void {
    this.collapsed.update((v) => !v);
  }
}
