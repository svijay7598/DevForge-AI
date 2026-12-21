# ADR-0011 — Character windows that remember which pages they crossed

**Status:** Accepted · Phase 4

## Context

Retrieval needs spans small enough to be precise and large enough to be
self-contained. Three approaches were on the table.

**Token-based chunking** sizes windows in the model's own units, which is
the right unit for a context budget. It needs a tokeniser, and the tokeniser
that matters belongs to the embedding model — which, per ADR-0010, cannot be
downloaded here. Chunking would then differ between a machine that has the
model and one that does not, and the chunk boundaries would move when the
model changed. Chunk boundaries moving is not cosmetic: `chunk_index` is part
of a citation's identity.

**Structural chunking** — split on headings, sections, requirement numbers —
produces the best chunks when the structure is real. Across BRDs, SRSs and
FRDs from different organisations it frequently is not: a heading may be bold
text, a table cell, or an unmarked line in all caps. Phase 6 will extract
requirement structure properly, with an agent that can be wrong visibly.

**Character windows with overlap.** Crude, predictable, no dependencies, and
identical on every machine. Chosen.

## Decision

`PageAwareChunker` cuts fixed character windows (`CHUNK_SIZE_CHARS`, default
1200) with an overlap (`CHUNK_OVERLAP_CHARS`, 150), and then does three
things that the crude version does not:

1. **Breaks at a natural boundary where one is nearby.** Paragraph, then
   sentence, then clause, then word — searching back at most 35% of the
   window. Beyond that it cuts bluntly rather than producing a chunk half the
   intended size.
2. **Never starts mid-word.** An overlap window is nudged forward to the next
   word boundary, bounded to 40 characters.
3. **Tracks which pages the window spans.** Pages are flattened into one
   string with their character offsets recorded, so a chunk knows it covers
   pages 4–5 rather than guessing 4. Blank pages are skipped but still
   consume their number, so page 3 stays page 3.

Two edge cases are handled deliberately rather than falling out:

* A **trailing fragment shorter than `CHUNK_MIN_CHARS`** is absorbed into the
  previous chunk instead of becoming a chunk of its own.
* A **whole document shorter than `CHUNK_MIN_CHARS`** is emitted as a single
  chunk anyway. Applying the minimum to the document would make short files
  permanently unsearchable — a silent, total failure.

## Consequences

* Chunking is deterministic and machine-independent, so `chunk_index` is
  stable and a re-embed without a re-extract keeps the same identities.
* A chunk may span a page boundary, and its citation says "pp. 4–5". That is
  the honest rendering; see ADR-0009.
* 1200 characters is roughly 300 tokens, which suits mpnet's 384-token
  window. If the embedding model changes, this number is the thing to
  revisit, and it is a setting rather than a constant for that reason.
* The citation **snippet** is not the first 400 characters of the chunk: it
  is a window centred on the question's terms. Taking the front of a
  1200-character chunk routinely produced snippets that did not contain the
  cited sentence, which makes a citation unverifiable at a glance.
