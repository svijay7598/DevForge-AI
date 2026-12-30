"""Finding requirements without a model.

This is the floor the feature stands on. With no credentials, no network and
no provider configured, a specification still yields a grounded requirement
set — because specifications are written in a convention this module can
read: a numbered reference, and a modal verb.

    REQ-010 The refund window shall be thirty calendar days from the date
    of delivery.

Nothing here guesses. Every candidate it produces is a span of text that
exists on a page, at offsets it reports, and every classification it makes
comes from something written in the sentence — a ``NFR-`` prefix, an
RFC-2119 modal, a term from an explicit keyword list. Where the sentence
does not say, the answer is
:attr:`~app.models.enums.RequirementKind.UNKNOWN` and the agent that can
read prose gets to decide instead.

Import contract **C11** forbids this module from importing ``app.llm``. The
claim "the deterministic path needs no credentials" is then checked by
``lint-imports`` rather than believed.
"""

from __future__ import annotations

import re

from app.models.enums import RequirementKind, RequirementPriority, RequirementSource
from app.schemas.extraction import (
    RequirementCandidate,
    SourceLocator,
    SourcePage,
    UnresolvedItem,
)

#: Shortest span treated as a requirement statement. Below this it is a
#: heading or a table cell, not something anybody can implement.
MIN_STATEMENT_CHARS = 25

#: Longest. A span this large is a whole paragraph the sentence splitter
#: failed to divide, and storing it as one requirement would produce
#: something no reviewer can approve or reject meaningfully.
MAX_STATEMENT_CHARS = 1000

#: An explicit identifier the document gave a requirement. The prefix is
#: captured because it classifies: a document that writes ``NFR-4`` has
#: already said what kind of requirement that is.
LABEL = re.compile(
    r"\b(?P<prefix>REQ|FR|NFR|BR|CON|US)[-_\s]?(?P<number>\d{1,5})\b",
    re.IGNORECASE,
)

#: RFC 2119 modals. Their presence is what makes a sentence a requirement
#: rather than a description, and which one is used is the only evidence of
#: priority a document usually offers.
_MUST = re.compile(r"\b(shall|must|is\s+required\s+to)\b", re.IGNORECASE)
_SHOULD = re.compile(r"\b(should|is\s+recommended\s+to)\b", re.IGNORECASE)
_MAY = re.compile(r"\b(may|can\s+optionally|is\s+permitted\s+to)\b", re.IGNORECASE)
_WONT = re.compile(r"\b(will\s+not\s+be\s+supported|is\s+out\s+of\s+scope)\b", re.IGNORECASE)

#: Terms that identify a quality attribute rather than a behaviour. Kept
#: short and specific on purpose: a loose list would classify most of a
#: document as non-functional, and a wrong kind is worse than ``UNKNOWN``
#: because a reviewer skims past a requirement filed in the wrong place.
_NFR_TERMS: dict[str, str] = {
    "performance": "performance",
    "latency": "performance",
    "response time": "performance",
    "throughput": "performance",
    "concurrent": "performance",
    "availability": "availability",
    "uptime": "availability",
    "failover": "availability",
    "disaster recovery": "availability",
    "scalab": "scalability",
    "encrypt": "security",
    "tls ": "security",
    "tls.": "security",
    "multi-factor": "security",
    "password": "security",
    "hashing": "security",
    "audit trail": "security",
    "security patch": "security",
    "authentication": "security",
    "authorisation": "security",
    "authorization": "security",
    "audit log": "security",
    "gdpr": "compliance",
    "pci dss": "compliance",
    "compliance": "compliance",
    "accessib": "accessibility",
    "wcag": "accessibility",
    "retention": "data-governance",
    "retained": "data-governance",
    "read-only form": "data-governance",
}

#: Prefixes that classify outright, because the document said so.
PREFIX_KINDS: dict[str, RequirementKind] = {
    "FR": RequirementKind.FUNCTIONAL,
    "US": RequirementKind.FUNCTIONAL,
    "NFR": RequirementKind.NON_FUNCTIONAL,
    "BR": RequirementKind.BUSINESS_RULE,
    "CON": RequirementKind.CONSTRAINT,
}

#: Markers an author leaves where they have not decided yet. Finding one is
#: a genuine result -- it is the document admitting a gap -- so it is
#: reported as unresolved rather than skipped.
_UNDECIDED = re.compile(
    r"\b(TBD|TBC|to\s+be\s+(determined|decided|confirmed|defined)|\?\?\?)\b",
    re.IGNORECASE,
)

#: Where one statement ends and the next begins: sentence punctuation
#: followed by a capital, or a line break introducing a bullet or a label.
_BOUNDARY = re.compile(
    r"(?<=[.!?])\s+(?=[A-Z0-9])"
    r"|\n\s*(?=(?:[-*•·]|\(?\d{1,3}[.)]|(?:REQ|FR|NFR|BR|CON|US)[-_\s]?\d))",
    re.IGNORECASE,
)

_WHITESPACE = re.compile(r"\s+")

#: Obligations strong enough to make an unlabelled sentence a requirement.
#: ``COULD`` and ``WONT`` are excluded: on their own they describe what is
#: permitted or excluded rather than what must be built, and without a
#: document-assigned identifier there is nothing else vouching for them.
_STRONG_MODALS = frozenset({RequirementPriority.MUST, RequirementPriority.SHOULD})

#: Confidence by how the statement announced itself. These are ordering
#: hints for a reviewer, not probabilities, and nothing branches on them.
_CONFIDENCE_LABELLED = 0.9
_CONFIDENCE_MODAL = 0.6


def extract_candidates(
    pages: list[SourcePage],
) -> tuple[list[RequirementCandidate], list[UnresolvedItem]]:
    """Read every page, return what the conventions reveal.

    Pure: no I/O, no model, no clock. Given the same pages it returns the
    same candidates in the same order, which is what lets the eval harness
    put a number on this engine and watch it over time.
    """
    candidates: list[RequirementCandidate] = []
    unresolved: list[UnresolvedItem] = []

    for page in pages:
        for start, end, raw in _statements(page.text):
            statement = _WHITESPACE.sub(" ", raw).strip()
            undecided = _UNDECIDED.search(statement)
            modal = _priority_of(statement)
            label = LABEL.search(statement)

            if undecided and (modal is not None or label is not None):
                # The document raised a requirement and then declined to
                # state it. That is exactly the thing this platform must
                # surface rather than quietly complete.
                unresolved.append(
                    UnresolvedItem(
                        note=statement,
                        reason=(
                            f"The source marks this as undecided ({undecided.group(0)}), so there "
                            "is no requirement to state yet. It needs a decision, not a guess."
                        ),
                        quote=raw,
                        document_id=page.document_id,
                        page_number=page.page_number,
                    )
                )
                continue

            if modal is None:
                # No obligation at all: a cross-reference, a heading, a
                # table-of-contents entry, or ordinary prose.
                continue
            if label is None and modal not in _STRONG_MODALS:
                # Unlabelled *and* merely permissive. "...may be referenced
                # from the traceability matrix" is a sentence about the
                # document, not an obligation on the system. A document that
                # means it to be a requirement numbers it, and a labelled
                # sentence is still accepted on any modal.
                continue

            candidates.append(_candidate(page, start, end, raw, statement, label, modal))

    return candidates, unresolved


def _candidate(
    page: SourcePage,
    start: int,
    end: int,
    raw: str,
    statement: str,
    label: re.Match[str] | None,
    priority: RequirementPriority,
) -> RequirementCandidate:
    prefix = label.group("prefix").upper() if label else None
    kind, category = _classify(statement, prefix)
    return RequirementCandidate(
        statement=statement,
        # Verbatim, so grounding has something real to find.
        quote=raw,
        source=RequirementSource.RULE,
        external_ref=_reference(label),
        kind=kind,
        category=category,
        priority=priority,
        confidence=_CONFIDENCE_LABELLED if label else _CONFIDENCE_MODAL,
        dependencies=_dependencies(statement, _reference(label)),
        rationale=None,
        locator=SourceLocator(
            document_id=page.document_id,
            page_number=page.page_number,
            char_start=start,
            char_end=end,
        ),
    )


def _reference(label: re.Match[str] | None) -> str | None:
    """The document's own identifier, normalised but not invented."""
    if label is None:
        return None
    return f"{label.group('prefix').upper()}-{int(label.group('number')):03d}"


def _dependencies(statement: str, own: str | None) -> tuple[str, ...]:
    """Other requirements this one names.

    A specification that says "subject to REQ-004" has stated a dependency,
    and losing it would hide a real relationship. Nothing is inferred: only
    references literally present in the sentence are recorded.
    """
    found = [_reference(match) for match in LABEL.finditer(statement)]
    seen: list[str] = []
    for reference in found:
        if reference and reference != own and reference not in seen:
            seen.append(reference)
    return tuple(seen)


def _classify(statement: str, prefix: str | None) -> tuple[RequirementKind, str | None]:
    """Kind and category, from evidence in the sentence or not at all.

    Order matters. An explicit prefix is the document's own classification
    and wins; a quality-attribute term is the next best evidence; and a
    plain modal sentence with neither is functional by the ordinary
    definition -- it states behaviour the system must exhibit. Anything
    else stays ``UNKNOWN`` for a person or the classifier agent to settle.
    """
    category = _category_of(statement)

    if prefix and prefix in PREFIX_KINDS:
        kind = PREFIX_KINDS[prefix]
        # A document that labelled it NFR has said so; keep any term we
        # found as the narrower category.
        return kind, category

    if category is not None:
        return RequirementKind.NON_FUNCTIONAL, category

    if _MUST.search(statement) or _SHOULD.search(statement):
        return RequirementKind.FUNCTIONAL, None

    return RequirementKind.UNKNOWN, None


def _category_of(statement: str) -> str | None:
    lowered = statement.lower()
    for term, category in _NFR_TERMS.items():
        if term in lowered:
            return category
    return None


def _priority_of(statement: str) -> RequirementPriority | None:
    """RFC 2119, in the order the strongest obligation wins.

    Returns ``None`` when the sentence carries no obligation at all, which
    is how a descriptive sentence is told apart from a requirement.
    """
    if _WONT.search(statement):
        return RequirementPriority.WONT
    if _MUST.search(statement):
        return RequirementPriority.MUST
    if _SHOULD.search(statement):
        return RequirementPriority.SHOULD
    if _MAY.search(statement):
        return RequirementPriority.COULD
    return None


def _statements(text: str) -> list[tuple[int, int, str]]:
    """Split a page into statements, keeping offsets into the original.

    The offsets are the point. A statement that cannot say where it came
    from cannot be grounded, and a requirement that cannot be grounded does
    not get stored -- so losing the offsets here would quietly disable the
    whole engine.
    """
    spans: list[tuple[int, int]] = []
    cursor = 0
    for boundary in _BOUNDARY.finditer(text):
        spans.append((cursor, boundary.start()))
        cursor = boundary.end()
    spans.append((cursor, len(text)))

    statements: list[tuple[int, int, str]] = []
    for start, end in spans:
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if MIN_STATEMENT_CHARS <= end - start <= MAX_STATEMENT_CHARS:
            statements.append((start, end, text[start:end]))
    return statements
