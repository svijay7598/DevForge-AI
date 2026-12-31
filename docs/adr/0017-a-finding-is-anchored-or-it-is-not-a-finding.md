# ADR-0017 — A finding is anchored, or it is not a finding

- **Status:** Accepted
- **Date:** 2026-12-31
- **Phase:** 6b — resolution, gaps and risk
- **Supersedes:** nothing. Extends [ADR-0016](0016-a-requirement-is-grounded-or-unresolved.md).

## Context

ADR-0016 settled what happens when an agent proposes a requirement: the
quote it supplies must appear verbatim in a page that was read, or the
proposal is recorded as `unresolved` and cannot be approved. One sentence,
mechanically checkable, and the whole of Phase 6a rests on it.

Phase 6b asks the questions a reviewer has next — what is missing, what
contradicts what, what is too vague to build, what will hurt later — and
**6a's guard does not transfer**. A gap is by definition absent from the
documents. There is nothing to quote. A guard that cannot be applied is a
guard that quietly stops existing, and "we check findings the same way we
check requirements" would have been false the moment the first gap was
written.

The failure this phase risks is specific and worse than an ungrounded
requirement. A model asked for gaps will find gaps. The output is a
confident, well-written paragraph about requirements that may not exist,
arriving on a screen that has spent a phase teaching reviewers that what it
shows is backed by a document.

## Decision

The rule is **restated**, not reused, in terms these outputs can satisfy:

> A finding must name requirements that really exist in the run it is
> about, and a finding that asserts what a requirement *says* must also
> carry a quote verified verbatim against the page text.

Each kind makes a different claim, so each is checked differently. Using
one check for all four would mean using the weakest one.

| kind | requirements it must name | quote |
|---|---|---|
| `conflict` | two or more, distinct | **required** — the claim *is* the wording |
| `ambiguity` | exactly one | **required** — likewise |
| `gap` | zero or more | none; anchored by `scope` instead |
| `risk` | one or more | none; a judgement, not a claim about wording |

Three rules hold across all four, and each closes a specific hole.

1. **Every requirement named must be real and in this run.** Not most of
   them. A model that names four real requirements and one invented one has
   invented one, and the invented one is the interesting part of its
   finding.
2. **Any quote present must ground, even where none is required.** What
   differs is the consequence: where the quote is the claim, failure
   refuses the finding; where it is decoration, the quote is dropped and
   the finding survives on its anchor. Nothing unverified is ever stored.
3. **A gap must name a real requirement or a category this run uses.** It
   is the one finding whose entire content is an absence, and without this
   it would be a free-text channel into the database — "this payments
   platform is missing a flight-booking module" is unfalsifiable and
   useless.

A refused finding is **counted**, not silently dropped. `unanchored_count`
on the run is this phase's `ungrounded_count`, and the UI says it out loud.
A run reporting several is a run whose surviving findings deserve more
scepticism; hiding the number would make the guard invisible exactly when
it mattered.

The enforcement is [`app/services/anchoring.py`](../../backend/app/services/anchoring.py),
beside `grounding.py`, reusing the same `PageIndex` rather than
reimplementing matching.

### Requirements are named by handle, not by identifier

The agents see `R1`, `R2`, `R3` — labels issued per call by
[`analysis_payload.py`](../../backend/app/agents/requirements/analysis_payload.py)
and resolved back by
[`analyst.py`](../../backend/app/agents/requirements/analyst.py). Three
reasons, in order:

1. A handle is run-local. `R7` means nothing outside the call it was issued
   in, so a finding cannot reference another run, another project or
   another tenant **even in principle**.
2. The mapping is ours. A model echoing a UUID back gets one character
   wrong and a real finding is lost to a typo.
3. Models reason noticeably better about `R7` than about
   `aaaaaaaa-0000-4000-8000-000000000010`, and the quality of the reasoning
   is the entire point of the phase.

**An unknown handle is not quietly dropped.** It resolves to a freshly
generated identifier that no row can carry, so the anchoring check refuses
the whole finding. The tempting repair — keep the handles that resolved,
drop the one that did not — is the dangerous one: "a conflict between R2,
R5 and R9" silently becomes "a conflict between R2 and R5", a well-formed,
reviewable, **false** finding that passes every other check. The count
rules cannot catch it. Only refusing the finding can.

Display references are read back from our own requirement records, never
from the model's reply. A near-miss identifier reads as authoritative on a
screen.

### A promoted clarification answer is marked `human`

Answering a question records the sentence, who said it and when, and writes
nothing else. Promoting it to a requirement is a separate, explicit action,
because a sentence typed into a box and a requirement the platform
generates code from should not be the same keystroke.

The requirement it creates is `proposed` — promotion says "this belongs in
the specification", approval says "and it is right" — and carries
`source_engine = human`.

This forced ADR-0016's invariant to widen. `requirement_evidence.document_id`
is `NOT NULL` and should stay that way, so a promoted requirement has **no
evidence rows at all** and the old rule would have made it permanently
un-approvable. Inventing a span for it would be precisely the laundering
this codebase exists to prevent. So:

> Every requirement traces to something outside the model: either an
> evidence row naming the document, page and verbatim span, **or** a named
> person who asserted it.

A person's name is provenance of a different kind, not an absence of one —
arguably a stronger one than a citation. It is the only requirement in the
system with no document behind it, and both the API and the UI say so,
which is what lets a Phase 8 agent ask "which requirements did a person
assert rather than a document state?" and get an honest answer.

### Approvals carry forward on unchanged text

Re-extracting a project used to discard every review decision. The match is
on `normalise_for_match(original_statement)` — the extractor's own words,
normalised the way grounding and merging already normalise them, so "the
same requirement" has one definition in the codebase.

- **Only unchanged text carries.** Matching on `REQ-010` instead would
  survive exactly the rewording where an approval should not.
- **Rejections carry too.** A rejection is a decision about the same
  sentence; re-proposing it makes the reviewer redo work they have done.
- **It is visible.** `carried_from_id` is set and the UI says "carried
  forward" rather than presenting an inherited approval as a fresh one. An
  approval nobody made this run, shown as though they did, is the same
  class of problem as an ungrounded requirement.
- **`unresolved` never carries.** Being unsourced is a property of the run,
  recomputed every time.

## Consequences

**Good.**

- An invented finding cannot be stored. The deterministic eval in
  `datasets/eval/requirements/findings/` runs seventeen hand-written cases
  — a conflict naming a requirement that does not exist, an ambiguity
  quoting wording the document does not contain, a gap in a subject the
  project never raises — through the real guard on every commit.
- Cross-tenant anchoring is impossible twice over: by handle scope, and by
  the identifier check.
- The guard is measurable. `unanchored_count` means a reviewer can tell a
  careful run from a confabulating one without reading every finding.
- Review decisions survive a re-extraction, which was the single most
  expensive thing about the feature in practice.

**Costs, stated plainly.**

- **Real findings are lost.** A conflict whose quote is paraphrased rather
  than copied is refused, even when the conflict is genuine. That is the
  same trade ADR-0016 made and it is made again deliberately: a reviewer
  who cannot trust the list will not read it, and one missing true finding
  costs less than one convincing false one.
- **A gap's `scope` anchor is the loosest rule here**, and it is loose on
  purpose — it is the one finding whose entire content is an absence. It
  can only ever establish that a gap is *adjacent to* something the
  documents raised, not that the gap is real.
- **The quote check is lexical**, inherited from grounding. It proves a
  sentence exists; it does not prove the finding reads it fairly.
- **A finding anchored to a requirement that is later edited** keeps its
  anchor, which is correct — the finding was about that requirement — but
  the quoted wording may no longer match the current statement. The
  requirement's `original_statement` is what the quote relates to, and the
  UI shows both.

## Alternatives considered

**One check for all four kinds.** Either demand a quote everywhere — which
suppresses every gap, the finding type with the most value — or demand none
— which lets a conflict assert whatever it likes about wording. Per-kind
checks are more code and the only honest option.

**Store refused findings for inspection.** Tempting, and rejected: a table
of unverified model output is exactly the thing somebody eventually renders
"just for debugging". The count is on the run and the reason is in the log,
which is enough to diagnose without creating a channel.

**Let an agent name requirements by `external_ref` (`REQ-010`).** Readable,
and wrong: those are strings out of a document, they are not unique across
projects, and a model producing a plausible `REQ-999` would produce
something the system had no way to refuse.

**Promote clarification answers automatically.** A clarification answer is
a sentence somebody typed in a box. Making it a requirement without a
second, deliberate action would put the shortest path in the system between
"a thought" and "something code is generated from".

**Match carry-forward on `external_ref`.** Simpler, and it carries an
approval across exactly the rewording where it should not survive.

## What this does not fix

- `ListQueueBroker` still has no acknowledgement. The redelivery guard
  makes a double delivery harmless; it does not make a *lost* delivery
  recoverable, so a worker death still strands a run at `queued`.
- Analysis reads an extraction, so a requirement the extractor missed
  cannot be the subject of a finding. The gap agent can only report what is
  missing from what was found.
- Nothing measures whether the model found the *right* gap. That is not
  deterministically testable, and the eval does not pretend to; it tests
  that an invented one never survives, which is the half that matters.
