import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { AuthService } from '@core/services/auth.service';
import { MIN_PASSWORD_LENGTH } from '@models/auth.models';
import {
  problemCorrelationId,
  problemMessage,
} from '@shared/utils/problem-detail';
import { AUTH_LAYOUT_STYLES } from './auth-layout.styles';

@Component({
  selector: 'df-register',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ReactiveFormsModule, RouterLink],
  template: `
    <div class="card">
      <div class="brand">
        <span class="mark" aria-hidden="true">DF</span>
        <div>
          <h1>Create your account</h1>
          <p class="subtitle">This also creates your organization</p>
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
          <label for="full_name">Full name</label>
          <input
            id="full_name"
            type="text"
            autocomplete="name"
            formControlName="full_name"
            [attr.aria-invalid]="isInvalid('full_name')"
          />
          @if (isInvalid('full_name')) {
            <span class="field-error">Tell us what to call you.</span>
          }
        </div>

        <div class="field">
          <label for="organization_name">Organization name</label>
          <input
            id="organization_name"
            type="text"
            autocomplete="organization"
            formControlName="organization_name"
            [attr.aria-invalid]="isInvalid('organization_name')"
          />
          <span class="hint">Your projects and teammates live inside this.</span>
          @if (isInvalid('organization_name')) {
            <span class="field-error">An organization name is required.</span>
          }
        </div>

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
            autocomplete="new-password"
            formControlName="password"
            [attr.aria-invalid]="isInvalid('password')"
          />
          <span class="hint">
            At least {{ minPasswordLength }} characters, with mixed case or a
            digit.
          </span>
          @if (isInvalid('password')) {
            <span class="field-error">
              Use at least {{ minPasswordLength }} characters.
            </span>
          }
        </div>

        <button type="submit" [disabled]="submitting()">
          {{ submitting() ? 'Creating account…' : 'Create account' }}
        </button>
      </form>

      <p class="swap">Already have an account? <a routerLink="/login">Sign in</a></p>
    </div>
  `,
  styles: [AUTH_LAYOUT_STYLES],
})
export class RegisterComponent {
  private readonly fb = inject(FormBuilder);
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);

  protected readonly minPasswordLength = MIN_PASSWORD_LENGTH;
  protected readonly submitting = signal(false);
  protected readonly errorMessage = signal<string | null>(null);
  protected readonly correlationId = signal<string | undefined>(undefined);

  /**
   * The password rule mirrors the server's, but only the length part. The
   * server is the authority — duplicating its full character-class logic here
   * would be two implementations to keep in step, and the API already returns
   * a readable message when it disagrees.
   */
  protected readonly form = this.fb.nonNullable.group({
    full_name: ['', [Validators.required, Validators.maxLength(200)]],
    organization_name: ['', [Validators.required, Validators.maxLength(200)]],
    email: ['', [Validators.required, Validators.email]],
    password: [
      '',
      [Validators.required, Validators.minLength(MIN_PASSWORD_LENGTH)],
    ],
  });

  protected isInvalid(
    control: 'full_name' | 'organization_name' | 'email' | 'password',
  ): boolean {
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
      await this.auth.register(this.form.getRawValue());
      await this.router.navigateByUrl('/dashboard');
    } catch (error) {
      this.errorMessage.set(
        problemMessage(error, 'Could not create the account.'),
      );
      this.correlationId.set(problemCorrelationId(error));
    } finally {
      this.submitting.set(false);
    }
  }
}
