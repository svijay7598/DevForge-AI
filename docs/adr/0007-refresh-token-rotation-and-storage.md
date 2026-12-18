# ADR-0007 — Refresh token rotation, family revocation, and where tokens live

**Status:** Accepted · Phase 2

## Context

The platform is a single-page Angular app talking to a stateless FastAPI
backend. There is no server-side session, so the browser must hold something
that proves who the user is. Two questions follow: what is stored, and what
happens when it is stolen.

A long-lived token is the simplest thing that works and the worst thing to
lose. A short-lived token forces the user to sign in constantly. The usual
answer — a short access token plus a long refresh token — only helps if the
refresh token's theft is *detectable*, otherwise it is a long-lived token
wearing a different name.

## Decision

**Access tokens** are JWTs, HS256, 30 minutes, and are held **in memory
only**. They are never written to `localStorage`, `sessionStorage`, or a
cookie. A reload loses them, which is fine, because:

**Refresh tokens** are opaque random strings, persisted in `localStorage`,
and on the server stored **only as a SHA-256 hash**. A database leak
therefore does not yield usable tokens.

**Every refresh rotates.** Presenting a refresh token marks it used and
issues a new one in the same `family_id`. Presenting an **already-used**
token means two parties hold it — the legitimate user and someone else — so
the entire family is revoked and everyone re-authenticates.

Verification is ordered: `used_at` is checked before `revoked_at` and before
`expires_at`, so a replay is always reported as a replay rather than being
masked by a later state.

## Consequences

**Good.** A stolen refresh token is single-use and self-reporting: the thief
either loses the race (their token is already spent) or wins it and the real
user's next refresh trips the alarm. Either way the window is one rotation,
not fourteen days. The access token cannot be read out of storage by anything
that outlives the tab.

**Bad.** The refresh token is still script-readable, so a successful XSS can
take it. That is the known limitation of any token-based SPA without a
server-side session; the mitigations above are what make it tolerable, not a
claim that it is solved. The real fix is an httpOnly, SameSite cookie issued
by a backend-for-frontend, which is a deployment-topology change rather than
a code change. Recorded here so the trade-off is a decision rather than an
oversight.

**Also bad.** Rotation makes concurrent refreshes hazardous: two tabs racing
would revoke each other's family. The client therefore performs a
**single-flight** refresh (`AuthService.refreshAccessToken`), shared by every
caller that asks while one is in progress.

## Notes

The revocation must be **committed before the error is raised**. The
request-scoped session rolls back on any exception, so revoking the family
and then raising `AuthenticationError` would discard the revocation — the
leaked family would keep working, and the code would look correct.
`test_reusing_a_refresh_token_revokes_the_whole_family` exists specifically
because this was briefly the behaviour.
