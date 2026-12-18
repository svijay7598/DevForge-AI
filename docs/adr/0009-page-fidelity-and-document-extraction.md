# ADR-0009 — Page numbers carry a stated fidelity

**Status:** Accepted · Phase 3

## Context

From Phase 4 onwards every answer DevForge produces is supposed to cite its
source: *"the retry budget is three attempts (Payments SRS, page 14)."* A
citation a reader cannot verify is worse than no citation, because it carries
the authority of a reference without the substance of one. So the page number
attached to a chunk of text has to mean something.

The problem is that the three formats we accept have three different
relationships with the idea of a page.

**PDF** is a page-description format. A page is a real object in the file,
PyMuPDF hands them to us one at a time, and page 14 is the page a reader sees
when they type 14 into their viewer.

**DOCX** has no pages at all. A `.docx` is a flow of paragraphs and tables.
Page breaks appear when something lays the document out — Word, LibreOffice,
a print driver — and the result depends on the renderer, the fonts installed,
the paper size and the zoom. Two people opening the same file can legitimately
see a sentence on different pages. `python-docx` does not paginate, and it is
right not to.

**Plain text and Markdown** have no pages and no page breaks either.

The tempting move is to paper over this: count characters, divide by some
"typical" page length, and emit page numbers for everything. That produces a
number for every citation and a uniform API. It is also a fabrication, and it
fails in the direction that costs the most — the reader goes to page 7, finds
nothing resembling the quote, and now distrusts every other citation too.

The opposite move — only cite PDFs — throws away the DOCX page breaks that
authors *did* write, which in practice line up with real pages often enough
to be useful for navigation.

## Decision

Extraction returns pages **and a statement of how much the numbering can be
trusted**. `PaginationFidelity` has three values, and every extractor must
pick one:

| Value | Meaning | Produced by |
|---|---|---|
| `exact` | The number is the page a reader sees in a viewer. | PDF |
| `approximate` | Derived from the author's explicit page breaks. Close, not authoritative. | DOCX |
| `none` | The document has no pages. The number is an index, not a location. | TXT, Markdown |

The fidelity is stored on `documents.pagination_fidelity`, returned beside
the pages by `GET /api/v1/documents/{id}/pages`, and travels with each
citation from Phase 4 onwards. The UI renders an exact page number plainly
and an approximate one with a qualifier, so the hedge reaches the person who
needs it rather than stopping at the API.

Three supporting decisions follow from the same principle:

**Blank pages are kept.** A PDF page with no text still occupies a number.
Dropping it would renumber every page after it, so page 9 would be served as
page 8 and every later citation would point one page short — silently, and
only in documents that happen to contain a blank page.

**A scan is a success, not a failure.** A PDF with no text layer parsed
correctly; it simply contains images of words. It is marked `ready` with
`has_text_layer = false` and a message saying so. Calling it a failure would
send the user looking for a corrupt file; calling it a clean success would
leave them wondering why retrieval never finds anything in it. OCR is out of
scope for Phase 3.

**DOCX tables are walked in body order.** `_iter_body` iterates
`body.iterchildren()` rather than reading all paragraphs and then all tables,
because requirement IDs live in tables and a requirement that arrives after
the document's conclusion has lost the context that gave it meaning.

### PyMuPDF is pinned below 2.x

`pymupdf>=1.26,<2`. PyMuPDF 2.0 hard-depends on `pymupdf-layout`, which pulls
`onnxruntime`, `numpy` and `protobuf` — a few hundred megabytes of ML runtime
in every API and worker image, for layout analysis we do not use. Per-page
text extraction is all Phase 3 needs. Revisit when a phase actually wants
layout analysis, and when it does, weigh the image size then.

## Consequences

**Good.** Nothing downstream has to guess. A retrieval result carrying
`fidelity: approximate` can be rendered honestly without the renderer knowing
anything about DOCX internals.

**Good.** The failure mode of a bad citation becomes visible rather than
silent. "Around page 3 of the BRD" is a claim a reader can evaluate; "page 3"
when the number is made up is not.

**Cost.** Three values to handle instead of one, in the API, the UI and every
future citation path. The alternative was one value that is sometimes a lie.

**Cost.** DOCX page numbers will disagree with what a user sees in Word
whenever the author relied on automatic pagination rather than explicit
breaks. `approximate` is the honest label for that, not a fix for it.

**Open.** A later phase could render DOCX to PDF (LibreOffice headless) and
extract from that, which would promote DOCX to `exact`. That buys a heavy
dependency and a sandboxing problem — LibreOffice parsing hostile input — so
it waits until someone actually needs it.

**Open.** OCR for scanned PDFs. The `has_text_layer` flag is already the
signal that would trigger it, so adding OCR later is a new branch in the
worker rather than a schema change.
