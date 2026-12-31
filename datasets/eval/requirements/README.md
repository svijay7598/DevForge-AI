# Requirement extraction — golden sets

`docs/AGENT_DESIGN.md` says agent quality is measured against golden sets
here, "not by whether the API returned 200". This is the first of them.

## What is measured

`orchid_payments.json` describes the SRS fixture at
`backend/tests/fixtures/documents/srs_payments.pdf` — the same document the
retrieval phases were measured against, so numbers from different phases are
about the same text.

Three metrics, all computed with **zero model calls**, which is why this runs
on every commit rather than nightly:

| metric | meaning | threshold |
|---|---|---|
| **recall** | labelled requirements in the document that were extracted | 1.00 |
| **precision** | extracted requirements that are real obligations | 1.00 |
| **grounding rate** | extracted requirements whose quote was found in a page | 1.00 |

The thresholds are 1.00 because this document is unambiguous: every
requirement is numbered and every numbered line states an obligation. A
threshold set below what the engine already achieves would let a regression
land unnoticed, which is the only thing an eval is for.

The model-in-the-loop suite — where thresholds are necessarily softer — is
not part of Phase 6a.

## How the golden set was built

By reading the document and listing what it says. The expectations were
written before the measurements were taken, and the two disagreements that
surfaced were resolved only after checking the document again:

* A sentence in the introduction describing the *document* — "Every
  requirement in this document ... may be referenced from the traceability
  matrix" — was being extracted as a requirement. The extractor was wrong
  and was changed: an unlabelled sentence whose only modal is "may" is
  prose, not an obligation on the system.
* Five unlabelled continuation sentences ("A refund requested after the
  refund window has closed shall be rejected...") *are* obligations and are
  correctly extracted, even though the document does not number them. They
  are listed under `unlabelled_obligations` so they count as neither misses
  nor false positives.

## Shape of a golden file

| key | meaning |
|---|---|
| `pages` | the document's text, one entry per page, so the file is readable in a diff |
| `requirements` | every identifier the document assigns, with the kind and priority a reader would give it |
| `unlabelled_obligations` | real obligations the document does not number |
| `must_not_extract` | sentences that look like requirements and are not — the precision test |
| `unresolved` | points the document leaves undecided, which must be reported rather than completed |

Add a file in the same shape and it is picked up automatically. Keep the
text in the file rather than referencing a binary: a golden set nobody can
read in a diff is a golden set nobody will maintain.

## `findings/` — the anchoring eval

A second set, in a subdirectory because it has a different shape and
because `test_requirement_eval.py` globs `*.json` in *this* directory only.

The files here measure Phase 6b's guard rather than extraction quality.
Each case is a hand-written finding — the kind a real model produces, good
and bad mixed — with the verdict the anchoring layer must reach and the
rule it must name when it refuses. **The negative cases are the point**: a
conflict naming a requirement that does not exist, an ambiguity quoting
wording the document does not contain, a gap in a subject the project never
raises.

We cannot deterministically test whether an agent found the *right* gap.
We can test that an invented one never survives, and that is the half that
matters. The page text is read from the golden file this one names in
`source`, so a quote that must ground is checked against the same text the
extractor reads and the two cannot drift.

| key | meaning |
|---|---|
| `source` | the extraction golden file whose pages the quotes are checked against |
| `requirements` | the set the cases anchor to, by `external_ref` |
| `cases` | one finding each, with `anchors` (the verdict) and `reason` when refused |
| `thresholds` | how many cases, and how many of each verdict — guards the eval against being quietly reduced to easy ones |

A case may list `unknown_refs`: those resolve to freshly generated
identifiers, which is exactly what `analyst.py` does with a handle it did
not issue, so the eval exercises the real path.
