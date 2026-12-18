import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import {
  FormBuilder,
  ReactiveFormsModule,
  Validators,
} from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { AuthService } from '@core/services/auth.service';
import {
  problemCorrelationId,
  problemMessage,
} from '@shared/utils/problem-detail';
import { AUTH_LAYOUT_STYLES } from './auth-layout.styles';

@Component({
  selector: 'df-login',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ReactiveFormsModule, RouterLink],
  template: `
    <div class="card">
      <div class="brand">
        <span class="mark" aria-hidden="true">DF</span>
        <div>
          <h1>Sign in</h1>
          <p class="subtitle">DevForge AI</p>
        </div>
      </div>

      @if (errorMessage(); as message) {
        <div class="form-error" role="alert">
          {{ message }}
          @if (correlationId(); as cid) {
            <code>Reference: {{ cid }}</code>
          }
        </div>
      }

      <form [formGroup]="form" (ngSubmit)="submit()" novalidate>
        <div class="field">
          <label for="email">Email</label>
          <input
            id="email"
            type="email"
            autocomplete="username"
            formControlName="email"
            [attr.aria-invalid]="isInvalid('email')"
          />
          @if (isInvalid('email')) {
            <span class="field-error">Enter a valid email address.</span>
          }
        </div>

        <div class="field">
          <label for="password">Password</label>
          <input
            id="password"
            type="password"
            autocomplete="current-password"
            formControlName="password"
            [attr.aria-invalid]="isInvalid('password')"
          />
          @if (isInvalid('password')) {
            <span class="field-error">Enter your password.</span>
          }
        </div>

        <button type="submit" [disabled]="submitting()">
          {{ submitting() ? 'Signing in…' : 'Sign in' }}
        </button>
      </form>

      <p class="swap">
        No account yet? <a routerLink="/register">Create one</a>
      </p>
    </div>
  `,
  styles: [AUTH_LAYOUT_STYLES],
})
export class LoginComponent {
  private readonly fb = inject(FormBuilder);
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected readonly submitting = signal(false);
  protected readonly errorMessage = signal<string | null>(null);
  protected readonly correlationId = signal<string | undefined>(undefined);

  protected readonly form = this.fb.nonNullable.group({
    email: ['', [Validators.required, Validators.email]],
    password: ['', [Validators.required]],
  });

  protected isInvalid(control: 'email' | 'password'): boolean {
    const field = this.form.controls[control];
    return field.invalid && (field.dirty || field.touched);
  }

  protected async submit(): Promise<void> {
    this.errorMessage.set(null);
    this.correlationId.set(undefined);

    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }

    this.submitting.set(true);
    try {
      await this.auth.login(this.form.getRawValue());
      // returnUrl is only ever set by the auth guard, from the route the user
      // was already trying to reach, so it is same-origin by construction.
      const returnUrl =
        this.route.snapshot.queryParamMap.get('returnUrl') ?? '/dashboard';
      await this.router.navigateByUrl(returnUrl);
    } catch (error) {
      this.errorMessage.set(
        problemMessage(error, 'Sign in failed. Please try again.'),
      );
      this.correlationId.set(problemCorrelationId(error));
    } finally {
      this.submitting.set(false);
    }
  }
}
