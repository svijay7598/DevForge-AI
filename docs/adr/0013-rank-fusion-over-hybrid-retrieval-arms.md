# ADR-0013 — Rank fusion over three retrieval arms

**Status:** Accepted, amended · Phase 5a; the fusion tie below was closed
in Phase 5b, see [ADR-0014](0014-citation-support-is-checked.md) for the
validation half of that phase

## Context

Phase 4 retrieved in one shot: embed the question, one ANN search, one
distance cut-off, answer or refuse. It had no way to notice it had retrieved
badly and no second attempt if it had.

The question was not *whether* to add keyword search but how to combine it
with the vector search already there. Three arms were measured against real
corpora before anything was built — a seven-document project while planning,
and the `srs_payments.pdf` fixture while implementing.

| query | vector | full text | trigram |
|---|---|---|---|
| `system requirements` | works | 0.033, ranks the BRD first | — |
| `sytem` (a typo) | works | **no such lexeme** | **0.737** |
| `refnud` (a typo) | works | **no such lexeme** | **0.429** |
| `REQ-010` | weak — an identifier carries no meaning | strong, exact | 0.5, undiscriminating |

Read the rows, not an average. Full text is precise on identifiers and has
nothing at all to say about a misspelling, because a typo is not a word the
corpus contains. Trigram survives the typo and cannot tell `REQ-010` from
`REQ-013`. Vector handles both of those and misses exact tokens.

No arm dominates. That is the argument for running all three.

## Decision

**Fuse by rank, not by score.** Reciprocal Rank Fusion: each arm contributes
`1 / (k + rank)`, summed, `k = 60`.

The alternative — normalise each arm's score and take a weighted sum — fails
on the evidence above. A `ts_rank_cd` of 0.033, a `word_similarity` of 0.737
and a cosine distance of 0.55 are three different scales measuring three
different things, and there is no normalisation that makes them comparable
without inventing a relationship that was never measured. Worse, an arm that
found *nothing* has to contribute nothing; under score fusion a dead arm's
zeros drag good candidates down, and the dead-arm case is not an edge case
here — it is the typo row of that table.

**The second attempt is allowed to lose.** On a weak grade the question is
reformulated from the corpus's own vocabulary and retrieval runs again, but
the rewrite is kept only if it grades *strictly* better. A tie keeps the
user's wording. A rewrite is a guess; a loop that keeps whatever it computed
last will sometimes replace a good set with a worse one.

**Reformulation repairs words from the corpus, never from a dictionary.**
Every replacement is a term the project's own documents contain, chosen by
trigram similarity above 0.4. A spell-checker would cheerfully "correct" a
product name or an acronym into an ordinary English word, and the user would
get a confident answer to a question they did not ask. The 0.4 floor is
measured, not chosen: Postgres scores `similarity('sytem', 'system')` at
0.444, so a floor of 0.55 would have failed the case that motivated the
feature.

**The LLM reranker is opt-in and off by default.** `retrieval_llm_rerank`
defaults to false so CI and a fresh clone run with no credentials. It is the
second place a model reads untrusted document text, so it reuses the
containment from the answering prompt, discards any index it did not ask
about, and falls back to fusion order when the provider fails.

## Consequences

### What this bought

Measured live, on the rebuilt stack: a misspelled question — *"How long is
the refnud window?"* — is answered correctly, with its top citation found by
all three arms at once (`near-spelling`, `keyword`, `meaning`). The three
arms agreeing is also what grades the result sufficient on the **first**
attempt, so the reformulation path never runs for it. That is the better
outcome, not a missing feature: a second round trip bought nothing.

### What it cost, and what is still wrong

**Full text had to stop being a filter.** `plainto_tsquery` ANDs every term
it produces. Asked *"What does REQ-010 say?"* against a corpus that plainly
contains REQ-010, it matched **nothing** — because no chunk also contains the
word "say". The arm abstained on essentially every natural-language question,
which made the arm this phase added dead weight, and no unit test could see
it. The fix ORs the lexemes and ranks by `ts_rank_cd`; `plainto_tsquery` is
still what sanitises the input, since it strips every operator and quote it
is given and only ever emits `&`, so rewriting that one operator in its
output cannot inject anything.

**Rank fusion ties, and the tie-break is arbitrary.** For that same
identifier question the keyword arm ranks the right chunk first and the
vector arm ranks it third, giving both candidates `1/61 + 1/63` — an exact
tie, broken by chunk UUID. Both land in the cited set, so no evidence is
lost, but which one a model reads first is luck. Weighting the arms by query
shape is retrieval *routing*, which is Phase 5b.

> **Closed in Phase 5b.** `classify_query` labels a question `lexical` when
> it carries an identifier-shaped token or a quoted phrase, and the keyword
> arm is then weighted `1.5`. Re-measured on the live stack against the same
> corpus and the same question, with the Azure embeddings that produce the
> disagreement:
>
> | | REQ-010 chunk | the other candidate | outcome |
> |---|---|---|---|
> | unweighted | 0.03227 | 0.03227 | tie, UUID decides — the wrong chunk won |
> | keyword × 1.5 | **0.04046** | 0.04020 | the right chunk wins |
>
> The weight is the smallest measured value that separates them; `2.0`
> separates them further (0.04866 against 0.04814) and was not chosen,
> because a larger weight buys no additional correctness here and costs more
> of the vector arm's say on questions that are only *partly* lexical.
> A `conceptual` question passes no weights at all, so the default path is
> byte-identical to this ADR's behaviour — pinned by a test.
>
> This tie is **embedding-specific**, and that matters for how it is tested.
> It needs a vector arm that disagrees with the keyword arm; under the
> offline `hashed-bow-v1` embedder the suite runs by default, the vector arm
> already ranks the REQ-010 chunk first, both arms agree, and weighting
> changes scores without changing order. The mechanism is therefore pinned
> in unit tests, where the disagreement is constructed exactly, and the
> integration test for this question is a regression guard that passes
> either way rather than a proof of the fix.

**A lexical hit has no distance, and says so.** `RetrievedChunk.distance` is
nullable now. A `ts_rank` is not a cosine distance and must not be rendered
as though it were one.

**Three arms share one session.** They are independent round trips and the
instinct is to overlap them, but they share one request-scoped
`AsyncSession`, which SQLAlchemy forbids using from two tasks at once. Giving
each arm its own connection would break the single transaction the rest of
the request relies on, to save a few milliseconds on three indexed lookups.
They run in sequence.

### Tenant isolation

`lexical.py` adds the first new SQL paths into `document_chunks` since Phase
4 — full text, trigram, and the vocabulary scan that reformulation reads.
`organization_id` and `project_id` are predicates on the same statement as
the ranking, never a filter applied afterwards, and all three are asserted
the way ADR-0008 requires: a second organisation retrieves **zero**.

The vocabulary scan is the subtle one. It returns no documents, so a leak
there would surface another organisation's wording one repaired word at a
time, without anything that looks like a document ever being returned.

## Alternatives rejected

**Weighted score fusion.** Rejected above: the scales are not comparable and
a dead arm is actively harmful.

**BM25 via an extension.** `pg_search` or an external index would rank better
than `ts_rank_cd`. Both are operational dependencies this phase does not need
— `pg_trgm` and the built-in text search were already provisioned, and the
measured gap was never ranking quality, it was that the arm did not exist.

**Reformulating with a model.** A model rewrites a query better than a
trigram scan does. It also costs a call on the slow path, needs credentials
the default stack does not have, and can invent terms the corpus does not
contain — the one thing corpus-derived repair cannot do.
