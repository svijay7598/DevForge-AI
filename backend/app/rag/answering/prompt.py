"""Building the grounded prompt.

The system instructions live in a versioned ``.md`` file beside this module
rather than in a Python string. Prompts get edited far more often than the
code around them, and a diff of a markdown file is reviewable in a way that
a diff of an embedded triple-quoted string is not. The version is in the
filename so a change is a new file, and an answer recorded last month can
still be traced to the instructions that produced it.

The other job here is containment. Retrieved text is untrusted: it came out
of a file someone uploaded, and an uploaded file can contain text written
specifically to subvert the model reading it. Three things guard that, and
none of them is sufficient alone:

1. The passages sit inside explicit delimiters, and the system prompt states
   that their contents are data.
2. Any sequence that could close those delimiters early is neutralised
   before the text goes in — otherwise a document containing
   ``</passages>`` could step outside the quoted region and have its next
   line read as instructions.
3. The model is given no tools on this call at all, so even a fully
   successful injection has nothing to reach for.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from app.models.enums import MessageRole
from app.schemas.generation import Passage, Turn

PROMPT_VERSION = "rag_answer.v1"
_PROMPT_DIR = Path(__file__).parent / "prompts"

#: The sentinel the model is told to emit when the passages do not answer the
#: question. Compared case-sensitively and only against the whole stripped
#: reply, so a passage that happens to discuss "insufficient evidence" cannot
#: turn a genuine answer into a refusal.
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"

#: Longest passage body sent to the model. Chunks are ~1200 characters, so
#: this is slack rather than a limit in practice; it exists so that a future
#: chunking change cannot quietly produce an unbounded prompt.
MAX_PASSAGE_CHARS = 4000

#: Anything that could terminate the data region early. Replaced with a
#: visible, inert marker rather than deleted: silently dropping text would
#: change what the document says.
_DELIMITER_BREAKOUT = re.compile(r"</\s*(passages?|instructions?|system)\s*>", re.IGNORECASE)
_NEUTRALISED = "[removed-markup]"

_CITATION = re.compile(r"\[(\d{1,3})\]")


@lru_cache(maxsize=4)
def load_system_prompt(version: str = PROMPT_VERSION) -> str:
    path = _PROMPT_DIR / f"{version}.md"
    if not path.is_file():
        raise FileNotFoundError(f"Prompt {version!r} not found at {path}.")
    return path.read_text(encoding="utf-8").strip()


def sanitise_passage_text(text: str) -> str:
    """Make one passage safe to embed in the data region.

    This is containment, not sanitisation of meaning: an instruction inside
    the text remains readable, and the model is told to treat it as quoted
    content. What is removed is only the ability to *escape the quoting*.
    """
    cleaned = _DELIMITER_BREAKOUT.sub(_NEUTRALISED, text)
    if len(cleaned) > MAX_PASSAGE_CHARS:
        cleaned = cleaned[:MAX_PASSAGE_CHARS].rstrip() + " [...]"
    return cleaned


def render_passages(passages: list[Passage]) -> str:
    blocks = [
        (
            f'<passage index="{passage.ordinal}" '
            f'document="{_attribute(passage.document_filename)}" '
            f'pages="{passage.page_label}" '
            f'page_fidelity="{passage.pagination_fidelity}">\n'
            f"{sanitise_passage_text(passage.text)}\n"
            "</passage>"
        )
        for passage in passages
    ]
    return "<passages>\n" + "\n\n".join(blocks) + "\n</passages>"


def build_messages(
    *,
    question: str,
    passages: list[Passage],
    history: list[Turn] | None = None,
    version: str = PROMPT_VERSION,
) -> list[BaseMessage]:
    """System instructions, prior turns, then the question and its evidence.

    Earlier turns are replayed as real message objects rather than pasted
    into the human message, so the model sees the same role boundaries it
    would in a live conversation — and so a previous *user* question cannot
    be mistaken for part of the current instructions.
    """
    messages: list[BaseMessage] = [SystemMessage(content=load_system_prompt(version))]

    for turn in history or []:
        if turn.role is MessageRole.USER:
            messages.append(HumanMessage(content=turn.content))
        else:
            messages.append(AIMessage(content=turn.content))

    messages.append(
        HumanMessage(
            content=(
                f"Question: {question.strip()}\n\n"
                f"{render_passages(passages)}\n\n"
                "Answer using only the passages above, citing each claim."
            )
        )
    )
    return messages


def parse_citations(answer: str, *, available: int) -> tuple[int, ...]:
    """Ordinals the answer referenced, in order of first appearance.

    Markers pointing at passages that were not supplied are dropped. A model
    inventing ``[7]`` when six passages were given has cited nothing; keeping
    the marker would produce a citation with no source behind it, which is
    the exact failure this whole design is meant to prevent.
    """
    seen: list[int] = []
    for match in _CITATION.finditer(answer):
        ordinal = int(match.group(1))
        if 1 <= ordinal <= available and ordinal not in seen:
            seen.append(ordinal)
    return tuple(seen)


def is_insufficient(answer: str) -> bool:
    return answer.strip().upper() == INSUFFICIENT_EVIDENCE


def _attribute(value: str) -> str:
    """Keep a filename from breaking out of the attribute it sits in."""
    return value.replace('"', "'").replace("<", "(").replace(">", ")")
