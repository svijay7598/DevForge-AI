import { ChangeDetectionStrategy, Component } from '@angular/core';
import { RouterOutlet } from '@angular/router';

import { ToastHostComponent } from '@shared/ui/toast-host.component';

/**
 * Root component.
 *
 * Deliberately thin. The application chrome (sidebar, topbar) belongs to the
 * authenticated layout route rather than to the root, so the sign-in and
 * register screens render on a bare page instead of inside a navigation frame
 * they cannot use.
 *
 * The toast host is here rather than in the shell so that notifications are
 * visible on the auth screens too.
 */
@Component({
  selector: 'df-root',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterOutlet, ToastHostComponent],
  template: `
    <router-outlet />
    <df-toast-host />
  `,
})
export class App {}
