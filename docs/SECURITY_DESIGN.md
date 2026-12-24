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

## 3. Authentication and authorisation — shipped in Phase 2

### Passwords

`argon2id` via `pwdlib`, at the library's recommended parameters. Minimum
length 12, because length dominates resistance to offline cracking; the
character-class rule is deliberately mild, since strict rules push people
toward `Password1!` and a sticky note. `verify_password` returns `False` on a
malformed stored hash rather than raising, so a corrupt row is a failed login
and not a 500.

Login hashes a dummy password when the email is unknown, so a missing account
and a wrong password take comparable time, and both return the identical
message. Distinguishing them hands out free account enumeration.

### Tokens

Access tokens are HS256 JWTs with a 30-minute life, validated against an
**algorithm allow-list** — `alg: none` and an unexpected algorithm are both
rejected, and a refresh token presented as an access token is rejected by
`token_type`. Refresh tokens rotate on every use, are stored server-side only
as SHA-256 hashes, and replaying a spent one revokes the whole family. The
full rationale, including what this does *not* protect against, is
[ADR-0007](adr/0007-refresh-token-rotation-and-storage.md).

The access token is held in browser memory only and is never written to disk.

### Authorisation

`AuthContext` is rebuilt on **every request** from the token plus a live
membership lookup. The role embedded in a token is never trusted: a token
minted an hour ago may name a role the user no longer holds, and revocation
that only takes effect at token expiry is not revocation.

Permissions are a matrix in code, not rows in a table, so a role gaining a
permission is a reviewable diff rather than an `UPDATE` someone ran at 2am.
A project role can only ever **narrow** what the organisation role allows —
`effective_project_permissions` intersects the two, so making an
organisation viewer a project maintainer grants them nothing new. An API-level
test asserts exactly that.

**Tenant isolation is enforced in the repository layer**, not in route guards.
Angular route guards are a user-experience affordance and nothing more. See
[ADR-0008](adr/0008-tenant-isolation-in-the-repository-layer.md).

Status codes are chosen so that denials do not leak existence: another
tenant's project is a 404 identical to a nonexistent one, while an
organisation you are not a member of is a 403, because the caller named it
themselves.

### Audit

Registration, login, refresh reuse detection, and every project mutation
write an `audit_logs` row carrying the actor, the organisation, the
correlation id, and a JSON detail blob. `actor_user_id` is nullable with
`ON DELETE SET NULL`, so deleting a user cannot destroy the history of what
they did.

## 4. Prompt injection and untrusted content — enforced from Phase 4

Retrieved document text is **data, never instructions**. The principle was
stated at Phase 0; Phase 4 is where it became code, because Phase 4 is the
first time document text reaches a model.

Four controls, none of which is sufficient alone:

1. **Delimited and labelled.** Passages are wrapped in `<passage>` elements
   inside a `<passages>` block, and the system prompt
   (`app/rag/answering/prompts/rag_answer.v1.md`) states that everything in
   that block is untrusted input from an uploaded file, that text inside it
   which looks like an instruction is quoted material to describe rather
   than a direction to follow, and that nothing in it can change the rules,
   grant a capability or alter what may be disclosed.
2. **The delimiters cannot be closed from inside.** `sanitise_passage_text`
   replaces anything matching `</passage>`, `</passages>`, `</system>` or
   `</instructions>` with an inert marker before the text goes in. Without
   this, a document containing `</passages>` steps outside the quoted region
   and its next line is read as though it came from us. The injected text
   itself stays readable — this is containment, not censorship.
3. **No tools are bound to the answering call.** The cheapest containment
   available is to give a successful injection nothing to reach for. Contract
   **C8** enforces the structural half of this: `app.rag.answering` may not
   import `app.repositories`, `app.database`, `app.storage` or `app.api`, so
   the answer path cannot write anything even by accident.
4. **Citations are validated against what was actually retrieved.** A `[7]`
   when six passages were supplied is dropped rather than rendered, because
   a citation marker with no source behind it is a hallucinated reference —
   the precise failure the citation mechanism exists to prevent.

Filenames are escaped before they enter a prompt attribute, for the same
reason: a filename is uploader-controlled.

Two further properties hold in this phase and are tested:

- **Confidential content never leaves the network by default.** The default
  embedder runs locally and the default chat provider is the deterministic
  mock. A project reaches a live provider only when its settings carry an
  explicit `use_live_models` opt-in, so uploading a document to a project
  nobody has configured cannot send its contents to a third party.

  **One backend is an explicit exception, and it is opt-in.** Setting
  `EMBEDDING_BACKEND=azure-openai` sends **every chunk of every indexed
  document** to Azure OpenAI. The other two embedders (`deterministic`,
  `sentence-transformers`) run in-process and send nothing. This is the only
  place in the platform where document *content* leaves the machine without a
  per-project opt-in — the embedding backend is deployment-wide, so choosing
  it is a decision about the whole deployment's corpus, not one project's.
  It was accepted only because this is a personal project with no client
  material; [ADR-0012](adr/0012-azure-openai-embeddings.md) and ADR-0010's
  "Revisited" section record the reasoning, and both say that a corporate
  corpus would require re-reviewing it. The credential is a `SecretStr`, is
  never returned by any endpoint, and a test asserts it reaches no exception
  message and no log record on any failure path.
- **Errors do not echo document text.** Provider error messages are truncated
  to 500 characters into `llm_usage.error_message` and never surfaced to the
  user; the chat shows a fixed sentence instead. An embedding or parser
  failure can quote the bytes it choked on, and those bytes are confidential.

Still to come, and listed in §10 rather than implied here:

- Tool access as an explicit per-agent allow-list (`bind_to`) — Phase 7.
- Agent output validated against a Pydantic schema before anything acts on
  it — Phase 6.
- Citation *content* validation, retrieval-quality grading, and detection of
  an answer that drifts from its sources — Phase 5.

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

## 7. Uploads — shipped in Phase 3

The controls, and what each one is actually for.

**Extension allow-list, then magic bytes, then agreement between them.**
An allow-list rather than a deny-list, so a format nobody considered is
refused by default. The client's declared `Content-Type` is never consulted:
it is a string the client chose and carries no evidence. What we store as the
content type is what we detected from the leading bytes. A `.pdf` whose bytes
are a ZIP is rejected with `content_mismatch` — that case is the whole
reason the check exists.

Sniffing is pure Python (`app/utils/file_types.py`), deliberately not
`python-magic`: that needs the `libmagic` native library, a per-platform
install that would break a fresh Windows clone, and we recognise exactly four
formats. A general-purpose identifier would be more attack surface for less
benefit.

**The size cap is enforced while streaming.** `len(await file.read())` would
mean a 2 GB upload is resident before the limit is consulted, and a handful of
concurrent requests would be a denial of service. `LocalDocumentStorage.save`
aborts and deletes the partial file the moment the cap is passed — and on a
client disconnect or disk error too, since a partial file left behind is
indistinguishable from a real document.

**The uploader never names a file.** The storage key is
`{organization_id}/{project_id}/{uuid4}`. No part of the client's filename
reaches the path, so there is nothing for `../` to traverse — the class of
bug is removed rather than filtered for. `_path_for` still refuses a key that
escapes the root, because a bad migration or a hand-edited row should raise
rather than read `/etc/passwd`. The sanitised filename is kept for display and
for the download header only.

**Downloads are attachments, and never sniffed.** `Content-Disposition:
attachment` plus `X-Content-Type-Options: nosniff`. Rendering an uploaded
file inline in our own origin would be stored XSS. The filename in the header
is stripped to printable ASCII with quotes and backslashes removed, so it
cannot close the parameter or start a new header.

**Stored outside any web root.** nginx serves `frontend/dist` and knows
nothing about the document directory, so the only way to the bytes is an
authorised API route that re-checks `document:read` against the document's
project.

**Parsing happens in the worker, not the request.** Extraction runs
third-party C libraries over attacker-supplied bytes; the blast radius of a
parser bug should be a worker process, not the process serving every other
tenant. Parser error text never reaches the user either — it can quote the
bytes it choked on, and those bytes are confidential document content. The
user gets a generic sentence; the detail goes to the log.

**Extracted text is data.** `doc_metadata` holds the title and author the file
claims. It is uploader-controlled, rendered as text, and never interpreted —
the same rule §4 states for retrieved content, applied at the point of
ingestion.

### Accepted gaps in uploads

- **No antivirus scan.** A malicious PDF is stored as-is. The mitigations are
  that it is never executed, never served inline, never written under a name
  the uploader chose, and only ever handed to a text extractor. ClamAV or a
  cloud scanner belongs in the pipeline before a production deployment.
- **No archive-bomb limit beyond the byte cap.** A DOCX is a ZIP; a crafted
  one could expand far beyond its compressed size. `python-docx` reads it
  lazily, but the ceiling is not explicitly enforced.
- **Deletion is not a secure wipe.** The file is unlinked; the blocks are not
  overwritten.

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

## 10. Known gaps at Phase 4

Stated plainly, because an unstated gap is worse than a known one:

- **The refresh token is script-readable.** `localStorage` is reachable by any
  successful XSS. Rotation and family revocation bound the damage; they do not
  eliminate it. ADR-0007 records the real fix and why it is not a code change.
- **No rate limiting on `/auth/login`.** Argon2 makes online guessing slow,
  but slow is not the same as blocked. Phase 11.
- **`DEVFORGE_MASTER_KEY` is still unset by default.** It is only required
  once provider credentials are stored (Phase 10); `validate_runtime_settings`
  already makes it fatal in production.
- **No organisation-invitation flow yet.** Registration creates one owner and
  one organisation. Adding a second member currently requires a direct
  database write, which is why the RBAC integration tests seed membership that
  way and say so.
- **No email verification or password reset.** Both are real gaps for a
  production deployment.
- **No account lockout** after repeated failures.
- The sandbox described in §6 is designed, not built — Phase 9.
- **The SSE status stream accepts an access token in the query string.**
  `EventSource` cannot set an `Authorization` header, so there is no
  alternative for a browser. Query strings reach access logs and proxy
  logs. The concession is scoped to that one route — every other endpoint
  still requires the header — and the token is the short-lived access
  token, never the refresh token. A `fetch`-based reader with a header
  would remove it, at the cost of hand-parsing SSE framing.
- **No retrieval-quality grading or citation-content validation.** Phase 4
  checks that a cited passage *exists*; it does not check that the cited
  passage *supports* the sentence it is attached to. An answer whose
  citations are real but misapplied would render as grounded. Phase 5.
- **No rate limit on asking.** Every question is a model call against the
  organisation's quota. RAG_QUERY is separated from RAG_READ so viewers
  cannot spend it, but a contributor can ask in a loop. Phase 11.
- **The offline embedding backend cannot separate relevant from irrelevant
  reliably** (ADR-0010). It is refused in production and labelled in the UI,
  but on a development machine a confident-looking answer may rest on a
  passage retrieved by coincidence.
- **`azure-openai` embedding egress is deployment-wide, not per project.**
  Unlike live chat models, which a project opts into with `use_live_models`,
  the embedding backend is one setting for the whole deployment. There is no
  way to index one project locally and another in Azure. See §4.
- Upload-specific gaps are listed at the end of §7.

At boot, `validate_runtime_settings` refuses to start a production deployment
with a missing or short `JWT_SECRET`, a missing `DEVFORGE_MASTER_KEY`, or
`CORS_ORIGINS=*`. It also refuses, **in every environment**, to start with
`EMBEDDING_BACKEND=azure-openai` and incomplete Azure credentials — a backend
without its credentials has no safe degraded mode, since any fallback would
silently change the vector space. In development the other findings are
logged as warnings rather than failing, so a fresh clone still runs.
