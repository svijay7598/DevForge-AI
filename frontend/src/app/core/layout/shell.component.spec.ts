import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { beforeEach, describe, expect, it } from 'vitest';

import { AuthService } from '@core/services/auth.service';
import { RAG_INSPECT } from '@models/diagnostics.models';
import { REQUIREMENT_READ } from '@models/requirements.models';
import { ShellComponent } from './shell.component';

class FakeAuthService {
  private granted = new Set<string>();
  readonly user = () => null;
  readonly activeOrganization = () => null;
  grant(...permissions: string[]): void {
    this.granted = new Set(permissions);
  }
  can(permission: string): boolean {
    return this.granted.has(permission);
  }
  logout(): Promise<void> {
    return Promise.resolve();
  }
}

describe('ShellComponent navigation', () => {
  let auth: FakeAuthService;

  beforeEach(() => {
    auth = new FakeAuthService();
    TestBed.configureTestingModule({
      imports: [ShellComponent],
      providers: [
        provideZonelessChangeDetection(),
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: AuthService, useValue: auth },
      ],
    });
  });

  async function render(): Promise<HTMLElement> {
    const fixture: ComponentFixture<ShellComponent> =
      TestBed.createComponent(ShellComponent);
    await fixture.whenStable();
    return fixture.nativeElement as HTMLElement;
  }

  it('hides the RAG pipeline entry from a user without the permission', async () => {
    const el = await render();

    expect(el.textContent).not.toContain('RAG Pipeline');
  });

  it('shows it as a real link to an owner', async () => {
    auth.grant(RAG_INSPECT);

    const el = await render();
    const link = Array.from(el.querySelectorAll('nav a')).find((a) =>
      a.textContent?.includes('RAG Pipeline'),
    );

    // A link, not the greyed-out "arrives in Phase N" treatment: the page
    // exists today, which is a different thing from being unbuilt.
    expect(link).toBeTruthy();
    expect(link?.getAttribute('href')).toBe('/rag-pipeline');
  });

  it('still shows unbuilt modules as disabled for everyone', async () => {
    auth.grant(RAG_INSPECT, REQUIREMENT_READ);

    const el = await render();
    const disabled = Array.from(el.querySelectorAll('nav .disabled')).map(
      (node) => node.textContent ?? '',
    );

    // The roadmap stays visible. Hiding a permission-gated page is about
    // who may use it; the phase labels are about what exists yet.
    expect(disabled.some((text) => text.includes('AI Agents'))).toBe(true);
  });

  it('hides requirements from a user without the permission', async () => {
    const el = await render();
    // Scoped to the nav: the brand tagline says the word too.
    const nav = el.querySelector('nav');

    expect(nav?.textContent).not.toContain('Requirements');
  });

  it('links requirements for a user who may read them', async () => {
    auth.grant(REQUIREMENT_READ);

    const el = await render();
    const link = Array.from(el.querySelectorAll('nav a')).find((a) =>
      a.textContent?.includes('Requirements'),
    );

    // Phase 6 is past currentPhase, which is still 4. The permission is
    // what makes the page real, exactly as it did for the RAG pipeline --
    // otherwise shipping a page would mean promoting every later
    // placeholder to a live 404.
    expect(link).toBeTruthy();
    expect(link?.getAttribute('href')).toBe('/requirements');
  });

  it('does not hide ordinary entries from a user with no permissions', async () => {
    const el = await render();

    expect(el.textContent).toContain('Dashboard');
    expect(el.textContent).toContain('Projects');
  });
});
