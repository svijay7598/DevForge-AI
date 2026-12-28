# ADR-0014 — A citation is checked, not assumed

**Status:** Accepted · Phase 5b

## Context

Since Phase 4 a citation has meant exactly one thing: *this passage was
retrieved, and the model referenced it*. It has never meant *this passage
supports this claim*. `_record_citations` stores what the model cited; the
UI renders it beside the sentence; nothing in between reads either.

For a product whose pitch is that every claim traces back to the page it
came from, that is the gap worth closing. A model that paraphrases a
passage into something the passage does not say produces an answer that
*looks* fully sourced, and the citation beside it is what makes it look
that way.

Phase 5b closes it the cheap way first, and leaves the expensive way
opt-in.

## Decision

### The deterministic check is the one that always runs

No model, no network, no credentials. Compare the words of the sentence
against the words of the passage it points at, and weight numbers far
above words.

Measured on the live stack against the `srs_payments.pdf` corpus, taking
the stack's own answers as the supported pairs and those same claims
against a different chunk of the same document as the unsupported ones —
the realistic failure being a plausible, on-topic passage that does not say
the thing:

| group | n | min | mean | max |
|---|---|---|---|---|
| real citation | 4 | 1.000 | 1.000 | 1.000 |
| wrong passage | 11 | 0.000 | 0.172 | 0.500 |

The groups separate, but the interesting row is the boundary. One wrong
pair scores **exactly 0.500**, which at `citation_support_min_overlap = 0.5`
the ratio alone would call *supported*. The number gate catches it first:

```
ratio=0.500  ->  unsupported: "This passage does not contain 013."
```

That is the argument for checking numbers before ratios rather than
blending them into one score. *"REQ-010 — thirty calendar days"* and
*"REQ-013 — one business day"* share most of their content terms, and the
part they do not share is the entire answer.

One pair the number gate does not catch (ratio 0.333, no digits to compare)
comes back **`unchecked`**, not `unsupported` — which is the next decision.

### Three verdicts, and the third is the point

**A false `unsupported` costs more than a missing one.** It undermines a
correct answer, and a reader who sees one wrong warning stops reading all
of them. So `unsupported` is reserved for the two cases that are hard to
argue with — a figure the passage does not contain, or a sentence sharing
almost nothing with the passage it cites — and everything ambiguous
abstains into `unchecked`.

`unchecked` also covers the case that is not an edge case at all: **the
model cited nothing.** `_record_citations` already records every retrieved
passage in that situation, and those were never claims of support. Judging
them would invent an assertion nobody made and turn an honest existing
behaviour into a wall of false alarms. `validate` returns `{}` for an empty
`cited_ordinals` and the column stays NULL.

NULL is distinct from `unchecked` throughout. Every citation written before
this phase predates the check; `unchecked` would assert that something
looked and could not tell, and nothing looked.

### The model validator is opt-in, off by default, and consulted last

`citation_llm_validation` defaults to **false**, the same shape as Phase
5a's reranker, so CI and a fresh clone still run with no credentials.

When it is on, it is asked **only about passages the deterministic check
returned `unchecked` for**. That containment is the design, not an
optimisation:

- Arithmetic runs first and is authoritative. A hostile passage cannot talk
  the system out of a numeric contradiction, because by the time the model
  is consulted that verdict is already final.
- It is the third place a model reads untrusted document text, so it reuses
  `sanitise_passage_text` from the answering prompt and truncates to 900
  characters.
- A provider failure degrades to the deterministic verdict. Never to
  `unsupported` — an outage must not manufacture warnings about correct
  answers.
- Anything outside a fixed verdict vocabulary is `unchecked`. Parsing
  matches whole words, because "unsupported" contains "supported".

## Consequences

### What this bought

Citations now carry a verdict, and `support_detail` says *why* in the one
case a reader needs it. The live drive answers the REQ-010 question with
both citations marked `supported` and **no warn chip** — a check that
cannot abstain quietly is a check nobody trusts, so the absence of false
alarms on a correct answer is the result, not the non-result.

### What it cost, and what is still wrong

**The check is shallow and knows it.** Term overlap cannot tell a claim
from its negation: *"a refund shall be queued for manual review"* and
*"shall not be queued for manual review"* share every content term. The
model validator exists for exactly that class, and it is off by default,
which means the default configuration does not catch it. Written down here
rather than papered over.

**One passage, one verdict, even for several sentences.** A model that
writes three sentences and cites once has attributed all three;
`claims_by_ordinal` judges only the last. Judging all three dilutes the
overlap and risks accusing a correct answer, so the cheaper mistake was
chosen deliberately — the check under-reaches rather than over-reaches.

**The corpus measured is small.** Four chunks, two answers, fifteen pairs.
It is enough to show the number gate catching the boundary case it was
built for, and not enough to tune a threshold finely. `0.5` is a setting
for that reason.

**Validation failure never loses an answer.** `_validate` swallows its
exceptions. A quality annotation that can destroy the thing it annotates is
worse than no annotation.

## Alternatives rejected

**An LLM classifier for query routing.** The routing half of this phase
(see [ADR-0013](0013-rank-fusion-over-hybrid-retrieval-arms.md)) classifies
by shape alone — an identifier-shaped token or a quoted phrase — with no
model call. A third model hook would have cost a call on every question for
less value than the two already present. If the two deterministic classes
prove too coarse, that is the moment to revisit.

**One blended support score.** Folding numbers into the term ratio as
heavily weighted terms would have let a long, wordy, mostly-matching claim
outvote a contradicted figure. The measurement above is precisely that
case: 0.500 overlap, wrong requirement number. Numbers gate; words rank.

**Marking uncited passages `unsupported`.** Discussed above — it converts
an honest behaviour into noise.

**Blocking the answer on an `unsupported` verdict.** Tempting, and wrong at
this confidence level. The check is a shallow heuristic that abstains by
design; letting it suppress answers would give a term-overlap ratio veto
power over the product's main output.
