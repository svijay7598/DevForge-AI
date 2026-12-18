import { ChangeDetectionStrategy, Component } from '@angular/core';

import { ShellComponent } from '@core/layout/shell.component';

@Component({
  selector: 'df-root',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ShellComponent],
  template: '<df-shell />',
})
export class App {}
