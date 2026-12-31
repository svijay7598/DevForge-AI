# ADR-0015 — Retrieval explains itself, to the owner

**Status:** Accepted · Phase 5c

## Context

By the end of Phase 5b the retrieval pipeline had three arms, rank fusion,
query routing, a bounded reformulation retry and citation validation — and
none of it was visible from the product. A document went in, an answer came
out, and nothing on screen said how the text had been split, which model had
embedded it, which arm had found a passage, or why one citation outranked
another.

That was already costing time. Verifying Phase 5a and 5b meant writing the
same throwaway script three times — `probe_arms.py`, `probe_test_arms.py`,
`probe_routing.py` — each re-running the arms by hand against the live
database to answer *"why did it cite that?"*. The measurement that settled
ADR-0013's fusion tie came out of one of them. A question that important
should not need a container shell.

## Decision

### The probe runs the pipeline; it does not reimplement it

This is the decision the phase turns on, and it is a direct lesson from
those three scripts: each was a *reconstruction* of retrieval, and each
needed rewriting as the real pipeline moved under it. A diagnostic that
reconstructs what it describes starts lying the moment the original
changes, and gives no warning when it does.

So `HybridRetriever._search` now returns `(chunks, trace)`, and `retrieve`
and `explain` both delegate to one private `_run`. The answer path and the
probe are the same code; the probe only keeps the working. `deps.py`
assembles the pipeline in a single `_build_retriever`, so the probe cannot
even be *configured* differently from the thing it explains — a probe
reporting a reranker the answer path is not running would be worse than no
probe at all.

### Owner-only, by construction

`ORG_ROLE_PERMISSIONS` grants `OrganizationRole.OWNER` `frozenset(Permission)`
— every member of the enum. So `Permission.RAG_INSPECT` is owner-only purely
by being absent from the admin, member and viewer sets. No new gating
mechanism, and a future edit that hands it to administrators is a visible
diff rather than a silent widening.

Why owner-only at all, given the data is the organisation's own?

- The probe **spends money**. Each run is a real embedding call producing no
  answer anybody asked for.
- Chunk text is the corpus in raw form. Any member could already read the
  documents, but a page that paginates the entire corpus by chunk is a
  different exposure from a citation beside an answer.
- Configuration is reconnaissance. Arm weights, thresholds and model
  identifiers tell a reader exactly how to shape a query — useful to an
  owner debugging, useful to an attacker who has a foothold.

An administrator is refused and keeps `rag:read` and `rag:query`, which is
asserted: the denial is narrow, and losing diagnostics is not losing the
product.

### The configuration snapshot is an allowlist, never a dump

`Settings` holds `jwt_secret`, `devforge_master_key` and six provider API
keys. The convenient way to build this endpoint is `settings.model_dump()`,
and the convenient way puts every one of them in a browser — not
necessarily today, but on the day somebody adds a credential and nobody
remembers that a diagnostics route serialises everything.

So the response models name each field by hand, and two tests guard them:

1. Every `SecretStr` field on `Settings`, **found by type**, must not appear
   as a key in a serialised snapshot.
2. No secret *value* may appear in the rendered JSON.

The second is not redundant. Injecting a deliberate leak proved it: a field
copied out under an innocuous name passed the name check and was caught only
by the value check. Both guards were verified by breaking them on purpose
and watching them fail.

## Consequences

### What this bought

The ADR-0013 measurement is now a page in the product. Driven live, asking
*"What does REQ-010 say?"* renders:

```
1  #1 · srs_payments.pdf  0.04046  meaning #3, keyword #1
2  #3 · srs_payments.pdf  0.04020  meaning #1, keyword #3
3  #2 · srs_payments.pdf  0.03982  meaning #4, keyword #2
4  #0 · srs_payments.pdf  0.03957  meaning #2, keyword #4
```

Those are the same numbers Phase 5b measured by hand through a container
shell — the arms disagreeing, the weighting breaking the tie, and the
REQ-010 chunk winning. The chunk inspector shows the same corpus split into
four windows with **measured** overlaps of 149, 148 and 142 characters
against a configured maximum of 150, which is the splitter preferring a real
break point, visible rather than asserted.

### It found a real bug on its first run

The page reported the embedding model as
`sentence-transformers/all-mpnet-base-v2` while the corpus was genuinely
embedded by `azure-openai:text-embedding-3-small:768`. The cause: the
snapshot read `settings.embedding_model`, and the Azure backend names its
own model and ignores that setting, which was never set in this deployment.

A page built to prevent exactly this class of mistake made it. The fix is to
ask the **embedder** what it is — `model_id`, `dimension`,
`carries_semantics`, `max_distance` — and to carry the configured setting
beside it so a divergence is shown rather than resolved silently in favour
of whichever value was picked. The page now says "setting ignored" in so
many words.

The general lesson is recorded here because it will recur: *a setting is
what someone asked for, and an object is what happened.* Diagnostics must
report the second.

### What it cost, and what is still wrong

**`_search` returning a tuple is less tidy.** Every caller now unpacks a
trace most of them discard. The alternative — a mutable collector passed
down, or a second search path — was worse: one hides the data flow, the
other recreates the duplication this phase exists to remove.

**The probe is unthrottled.** Owner-only is the only thing limiting how
often a real embedding call can be fired. Acceptable while the audience is
one person debugging; a rate limit belongs with the quota work in Phase 10.

**Chunk listing is capped at 200.** A larger document is silently truncated
rather than paginated. Stated in the repository method and not yet surfaced
in the UI.

**A snippet can still mislead.** It is centred on the first query term the
chunk contains, which fixed the case that misled *me* — `REQ-010` sits 550
characters into its chunk, so the original head-anchored extract omitted the
term and made a correct result read like a wrong one. A chunk matching on a
term the question does not contain still shows its head.

## Alternatives rejected

**Panels on the document and chat screens.** Closer to the data, but it puts
debug affordances in the everyday flow and spreads one permission check
across three components. One page is one thing to gate and one thing to
test.

**Letting the page edit configuration.** A screen that both explains and
changes the pipeline makes every explanation on it a moving target, and
turns a read-only permission into a write one. The page reads.

**Showing the raw `Settings` object behind a redaction filter.** A denylist
fails open: the field added next quarter is exposed until somebody notices.
The allowlist fails closed — a new setting is invisible until added
deliberately.

**Reconstructing retrieval inside the diagnostics service.** Discussed
above. It is what the three throwaway scripts did, and all three drifted.
