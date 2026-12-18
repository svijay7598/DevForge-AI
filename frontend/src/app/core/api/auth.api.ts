import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { environment } from '@env/environment';
import {
  CurrentUser,
  LoginRequest,
  RegisterRequest,
  TokenResponse,
} from '@models/auth.models';
import { skipErrorToast } from '../interceptors/http-context';

/**
 * Typed façade over /api/v1/auth.
 *
 * Every auth call opts out of the automatic error toast: the login and
 * register forms render failures inline next to the field that caused them,
 * and a silent background refresh must never produce a toast at all.
 */
@Injectable({ providedIn: 'root' })
export class AuthApi {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiBaseUrl}/api/v1/auth`;

  register(payload: RegisterRequest): Observable<TokenResponse> {
    return this.http.post<TokenResponse>(`${this.base}/register`, payload, {
      context: skipErrorToast(),
    });
  }

  login(payload: LoginRequest): Observable<TokenResponse> {
    return this.http.post<TokenResponse>(`${this.base}/login`, payload, {
      context: skipErrorToast(),
    });
  }

  refresh(refreshToken: string): Observable<TokenResponse> {
    return this.http.post<TokenResponse>(
      `${this.base}/refresh`,
      { refresh_token: refreshToken },
      { context: skipErrorToast() },
    );
  }

  logout(refreshToken: string): Observable<void> {
    return this.http.post<void>(
      `${this.base}/logout`,
      { refresh_token: refreshToken },
      { context: skipErrorToast() },
    );
  }

  me(): Observable<CurrentUser> {
    return this.http.get<CurrentUser>(`${this.base}/me`, {
      context: skipErrorToast(),
    });
  }
}
