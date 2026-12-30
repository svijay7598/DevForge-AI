"""Agent #2 — BRD extraction.

Reads normalised document text and reports the obligations it states, plus
the business context around them. It does not interpret, prioritise or
design; agent #3 classifies and Phase 6b reasons. The split is the one
``docs/AGENT_DESIGN.md`` argues for: extraction is mechanical and cheap,
interpretation is neither, and separating them means re-interpreting does
not mean re-reading three hundred pages.

The containment here is the same as the RAG answer path's, for the same
reason — this text came out of a file someone uploaded:

1. pages sit inside explicit delimiters and the prompt states they are data;
2. anything that could close those delimiters early is neutralised first;
3. no tools are bound to the call, so a successful injection has nothing to
   reach for.
"""

from __future__ import annotations

import re
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents.base import Agent, AgentCall
from app.agents.requirements.schemas import BrdExtraction
from app.models.enums import TaskRole
from app.schemas.extraction import SourcePage

PROMPT_VERSION = "brd_extraction.v1"
SCHEMA_NAME = "brd_extraction"

#: Characters of document text sent in one call. A model with a large
#: context window can take more, but a bound that does not depend on the
#: provider keeps cost predictable and keeps one oversized document from
#: becoming one enormous bill.
MAX_BATCH_CHARS = 24_000

#: Anything that could terminate a data region early, neutralised rather
#: than deleted -- silently dropping text would change what the document
#: says, and what the document says is the entire subject here.
#:
#: The list covers every delimiter either requirement agent uses, not just
#: this one's: the same function sanitises candidate statements for the
#: analysis agent, and a document that could close ``</quote>`` there would
#: escape the quoting just as effectively. ``output_schema`` is included
#: because a document presenting its own schema block could otherwise
#: redirect the prompted fallback path.
_DELIMITER_BREAKOUT = re.compile(
    r"</?\s*(pages?|document|instructions?|system|requirements?|statement|quote|output_schema)"
    r"(\s[^>]*)?>",
    re.IGNORECASE,
)
_NEUTRALISED = "[removed-markup]"


class BrdExtractionAgent(Agent[BrdExtraction]):
    """Finds the requirements a document states, and quotes them."""

    role = TaskRole.EXTRACTION
    prompt_version = PROMPT_VERSION
    output_model = BrdExtraction
    schema_name = SCHEMA_NAME

    @property
    def prompt_directory(self) -> str:
        return str(Path(__file__).parent / "prompts")

    def build(self, **kwargs: object) -> AgentCall:
        pages = kwargs["pages"]
        if not isinstance(pages, list):
            raise TypeError("pages must be a list of SourcePage.")
        return AgentCall(
            messages=[
                SystemMessage(content=self.system_prompt),
                HumanMessage(
                    content=(
                        f"{render_pages(pages)}\n\n"
                        "Report the requirements these pages state, each with a quote "
                        "copied exactly from the text above."
                    )
                ),
            ],
            metadata={"pages": str(len(pages))},
        )


def render_pages(pages: list[SourcePage]) -> str:
    """The data region: every page, labelled, delimited and neutralised."""
    blocks = [
        (
            f'<page number="{page.page_number}" '
            f'document="{_attribute(page.document_filename)}" '
            f'page_fidelity="{page.pagination_fidelity}">\n'
            f"{sanitise(page.text)}\n"
            "</page>"
        )
        for page in pages
    ]
    return "<pages>\n" + "\n\n".join(blocks) + "\n</pages>"


def batch_pages(
    pages: list[SourcePage], *, max_chars: int = MAX_BATCH_CHARS
) -> list[list[SourcePage]]:
    """Group pages into calls that fit.

    Pages are never split across calls. A requirement broken in half would
    be quoted in half, and half a quote grounds against nothing -- the
    requirement would be lost precisely because it straddled a boundary we
    chose. A single page larger than the budget still goes alone rather
    than being cut.
    """
    batches: list[list[SourcePage]] = []
    current: list[SourcePage] = []
    size = 0

    for page in pages:
        length = len(page.text)
        if current and size + length > max_chars:
            batches.append(current)
            current, size = [], 0
        current.append(page)
        size += length

    if current:
        batches.append(current)
    return batches


def sanitise(text: str) -> str:
    """Make page text safe to embed in the data region.

    Containment, not censorship: an instruction inside the text stays
    readable, and the prompt tells the model to treat it as quoted content
    and report it. What is removed is only the ability to *escape the
    quoting*.
    """
    return _DELIMITER_BREAKOUT.sub(_NEUTRALISED, text)


def _attribute(value: str) -> str:
    """Keep a filename from breaking out of the attribute it sits in."""
    return value.replace('"', "'").replace("<", "(").replace(">", ")")
