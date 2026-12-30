# ADR-0016 — A requirement is grounded, or it is unresolved

**Status:** Accepted · Phase 6a

## Context

Phase 6a is the first phase to produce the artefact the product exists for:
a set of requirements extracted from a customer's documents and signed off
by a person. Everything downstream is built from that set — architecture in
Phase 8, code in Phase 9 — so a requirement that nobody wrote is not a
cosmetic defect. It becomes a database table, then an endpoint, then a
feature, and the first person who notices is the customer reading a demo.

[AGENT_DESIGN.md](../AGENT_DESIGN.md) already names it: *"A fabricated
requirement that reads plausibly is the single most expensive failure this
system can produce."* The implementation plan's Phase 6 entry says the same
thing as an instruction — *"unknowns must be marked `unresolved`, never
invented"*.

An instruction to a model is not a control. The model that invents
`REQ-027` is the same model we would be asking to confess it. So the phase
needed a mechanism that does not depend on the model's cooperation, and
Phase 5b had already built the shape of one: [ADR-0014](0014-citation-support-is-checked.md)
established that a citation is *checked* against its source and the answer
abstains rather than asserts. Phase 6a applies that one layer up.

## Decision

### Every stored requirement carries a verbatim span, verified before the write

The rule in full: an extractor — rules or agent — produces a *candidate*
carrying a quote. Before the row is written, `app/services/grounding.py`
searches the project's real `document_pages.text` for that quote. Found, and
the requirement is stored with the document, page, character offsets and the
page's `pagination_fidelity`. Not found, and it is stored as `unresolved`
with the reason, and counted on the run as `ungrounded_count`.

Two relaxations are allowed, and only two: whitespace is collapsed and case
is ignored. There is no fuzzy matching, no edit distance, no "close enough".
A near-miss is a different sentence, and a system that accepts near-misses
is a system where one changed word — *shall* to *shall not* — passes the
check.

The consequences are deliberate and sharp:

- **An extractor cannot assert provenance.** `RequirementCandidate` carries
  an optional `SourceLocator`, and even that is verified rather than
  trusted. A wrong locator degrades to a search, not to a false citation.
- **Traceability is a by-product, not a second feature.** Grounding has to
  find the page in order to verify, so the page number comes free. The
  anti-fabrication control and the traceability matrix are the same code.
- **An `unresolved` entry cannot be approved.** The service refuses it, the
  UI does not render the control, and both are tested. Approval is the gate
  later phases generate from; letting an open question through it is the
  precise path by which an invention becomes a feature.

### Two engines, because they do different jobs

`app/agents/requirements/rules.py` finds labelled `REQ-\d+` statements and
unlabelled obligations deterministically, with no model and no network.
Agent #2 reads prose for objectives, stakeholders and processes, and finds
what the rules missed. Agent #3 classifies the union. `source_engine`
records `rule`, `model` or `both`, and the screen shows it.

This is not redundancy for its own sake. It preserves the property every
phase since Phase 4 has kept: **the platform works with no credentials at
all.** With no model configured the rules alone produce a complete, fully
grounded, fully reviewable requirement set — and the run says so in plain
words rather than presenting a short list as a short specification.

Import contract **C11** makes that claim checkable rather than aspirational:
`app.agents.requirements.rules` and `.merge` may not import `app.llm`.
Adding one import breaks `lint-imports`. Contracts went 10 → 11.

### The mock answers schemas, so the agent path is testable offline

`docs/AGENT_DESIGN.md` requires agent output to come through
`with_structured_output`. Taken literally that would have made Phase 6a the
first phase whose feature cannot run in CI: the default provider with no
credentials is `MockChatModel`, a `SimpleChatModel` with no tool calling.

So `app/agents/structured.py` uses provider-native constrained decoding
where it exists and falls back to appending the JSON Schema to the prompt,
with **Pydantic validation on both paths**. The fallback is not a weaker
contract on the output; it is a weaker guarantee about how the output was
produced, which the returned flag records and the run stores.

`MockChatModel` gained a matching branch: it recognises the schema block and
emits schema-valid JSON *derived from the obligations in the prompt* — the
same discipline its docstring already argued for, which is that its output
should be checkable rather than convincing. Every grounding, authorisation,
isolation and review test in the suite runs against it, with no network.

## Consequences

### Good

- A fabricated requirement cannot reach the database. Not "is unlikely to":
  the write path has no branch that stores an unverified quote.
- A reviewer sees the document, the page and the sentence next to every
  requirement, and can go and check.
- The whole feature is testable, and tested, with zero credentials.
- Running the same project with and without a model produces the same
  grounded set, differing only in coverage and classification. Verified
  both ways against a live Gemini key and against no key at all.

### Bad, and accepted

- **Grounding is lexical.** It proves a sentence exists in the document. It
  does not prove the extracted statement is a fair reading of it — the same
  limitation ADR-0014 records for term-overlap citation support.
- **A requirement spread across two pages does not ground** unless the
  extractor quotes from one of them. Page-spanning quotes were considered
  and rejected for this phase: joining page text to search across the seam
  would make character offsets meaningless, and offsets are what let a
  reader find the sentence.
- **Verbatim quoting costs output tokens.** An extraction agent emits
  roughly as much text as it reads. That is what made a stale global
  `LLM_MAX_OUTPUT_TOKENS=1536` truncate every reply mid-string, and the
  symptom was "invalid JSON", not "out of room". The ceiling is now opt-in
  (`0` = use the role's budget) and a truncated reply says so by name.
- **A second run replaces the list rather than merging into it.** The
  project's requirements are the latest run's; earlier runs stay readable by
  id. Merging across runs — carrying approvals forward onto re-extracted
  text — is a real feature and is not this one. Phase 6b's problem.

### Found by running it, not by testing it

Three defects reached the browser with a green suite behind them, and each
is now pinned by a test that fails without its fix:

1. **The worker never imported `requirement_tasks`,** so every run sat at
   `queued` for ever while taskiq logged one warning. `tests/unit/test_worker_registration.py`
   now reads `docker-compose.yml` and fails if a module declaring a
   `@broker.task` is not named to the worker.
2. **A redelivered task re-extracted everything** and died partway through
   on `uq_requirement_run_ordinal`. The task now refuses a run that is not
   `queued`.
3. **Gemini rejects this phase's schema outright** — HTTP 400, "too many
   states for serving" — at `ainvoke`, not at `with_structured_output`. The
   adapter now treats `ModelInvalidRequestError`, and only that, as "no
   native structured output *for this schema*" and takes the prompted path.
   A rate limit still propagates; retrying that in a different shape spends
   a second call to fail the same way.

## Alternatives considered

**Trust the model and check later.** Store what the agent says, flag
suspicious entries for review. Rejected: the reviewer's attention is the
scarcest resource in the loop, and a list where most entries are real
trains them to approve. The check has to happen before the write.

**A second model as a verifier.** A critique agent judging whether each
requirement is supported. Rejected for this phase: it costs a call per
requirement, it fails in correlated ways with the extractor, and the
deterministic check is both free and stronger — string containment admits
no interpretation. Phase 6b's gap and risk agents are where a second
opinion earns its cost.

**Embedding similarity instead of exact matching.** Rejected for the reason
the whole ADR exists: cosine similarity between "card numbers shall never be
persisted" and "card numbers shall be persisted" is very high.
