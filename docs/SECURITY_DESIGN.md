# Security Design

## 1. Threat model, briefly

DevForge ingests customer documents, calls third-party LLM APIs and generates
code. The three things that can go badly wrong are: **a document exfiltrates
data or hijacks an agent**, **a credential leaks**, and **generated code
executes somewhere it shouldn't**. Everything below is organised around those.

## 2. Secrets

- `.gitignore` was the **first commit in this repository**, before any other
  file existed, so `.env` was never stageable.
- `.env.example` documents variable *names* only. CI fails the build if a long
  value ever appears next to a key-shaped name, and gitleaks scans history.
- Secrets are typed `SecretStr`. Tests assert they appear in neither `repr()`
  nor `model_dump()`.
- Provider API keys submitted through the admin API are stored encrypted
  (Fernet envelope encryption under `DEVFORGE_MASTER_KEY`) and are **never
  returned** — reads expose only `key_last_four` and a fingerprint.
- No module reads `os.environ` directly; everything goes through
  `get_settings()`. One place to audit.
- Logs never carry credentials, document content or personal data.

## 3. Authentication and authorisation (Phase 2)

- JWT access + refresh tokens.
- Role-based access control, organisation-level isolation, project-level
  permissions.
- **Authorisation is enforced in the repository layer**, not in route guards.
  Angular route guards are a user-experience affordance and nothing more; a
  tenant filter that lives only in the frontend is not a security control.
- Every mutation writes an audit record.

## 4. Prompt injection and untrusted content

Retrieved document text is **data, never instructions**. Concretely:

- Retrieved content is delimited and labelled as untrusted in every prompt.
- System instructions and tool permissions are never derived from document
  content.
- Tool access is an explicit allow-list per agent — an agent cannot call a
  tool it was not granted, whatever a document says.
- Tool *output* is likewise never treated as instructions.
- Agent output is validated against a Pydantic schema before anything acts on
  it.

## 5. MCP and tools

- Explicit schemas for every tool; inputs validated before execution.
- Per-agent allow-lists (`bind_to`), not global binding.
- Execution timeouts, and every invocation logged.
- Access scoped by project and user.
- **No unrestricted host shell access, ever.**

## 6. Generated code execution

Generated code is treated as hostile input.

- It **never** executes on the application host.
- Validation runs in an isolated container with: no network, capped CPU and
  memory, a wall-clock timeout, a read-only filesystem apart from one scratch
  mount, and a non-privileged user.
- The environment is destroyed after each run.
- Sensitive actions require explicit human approval.
- An LLM is never permitted to run arbitrary shell commands.

## 7. Uploads

- Extension **and** magic-byte validation — never trust the declared MIME type.
- Size limits enforced before the file is read into memory.
- Stored outside the web root, served only through authorised endpoints.
- Filenames sanitised; the stored name is generated, never the user's.

## 8. Transport and API

- CORS restricted to a configured origin list (never `*` in production).
- Rate limiting on authentication and LLM-backed endpoints.
- All input validated by Pydantic at the boundary.
- Errors return RFC 7807 with a correlation id and **no internal detail** —
  a regression test asserts that an exception message cannot reach the client.
- API docs are disabled in production.

## 9. Supply chain

- Python dependencies pinned in `uv.lock`; CI installs with `--frozen`, so an
  unlocked edit fails the build.
- npm pinned in `package-lock.json`, installed with `npm ci`.
- Bandit blocks on medium severity and confidence; `pip-audit` and
  `npm audit` report advisories.
- Containers run as a non-root user.

## 10. Known gaps at Phase 1

Stated plainly, because an unstated gap is worse than a known one:

- No authentication exists yet — Phase 2.
- `JWT_SECRET` and `DEVFORGE_MASTER_KEY` are unset by default; Phase 2 makes
  them mandatory in non-development environments at boot.
- No rate limiting yet — Phase 11.
- The sandbox described in §6 is designed, not built — Phase 9.
