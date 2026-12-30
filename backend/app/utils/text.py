"""Text normalisation shared by anything that compares document text.

Grounding a requirement and deciding whether two extractors found the *same*
requirement are the same question asked twice, so they must normalise
identically. Two copies of "collapse whitespace and lowercase" that drift
apart would mean a quote that grounds against a page but does not match the
candidate it came from — a bug that looks like a merge problem and is
actually a punctuation problem.

So there is one definition, in two forms: one that returns the string, and
one that also returns the map back to the original offsets. A test asserts
they agree on the string.

The normalisation is deliberately minimal. It collapses whitespace runs and
case, and nothing else. It does **not** strip punctuation, expand
contractions or stem words, because every one of those would let a
paraphrase pass for a quote — and refusing paraphrases is the entire point
of the comparison in :mod:`app.services.grounding`.
"""

from __future__ import annotations


def normalise_for_match(text: str) -> str:
    """Collapse whitespace runs to one space, and case to lower."""
    return " ".join(text.split()).lower()


def normalise_with_offsets(text: str) -> tuple[str, list[int]]:
    """As :func:`normalise_for_match`, plus a map to the original offsets.

    ``offsets[i]`` is the index in ``text`` of the character that produced
    the normalised string's ``i``-th character. That map is what lets a
    match report offsets into the *stored* text, so a reader can be taken
    to the real sentence rather than to a string nobody has.
    """
    characters: list[str] = []
    offsets: list[int] = []
    in_space = False

    for position, character in enumerate(text):
        if character.isspace():
            if in_space or not characters:
                in_space = True
                continue
            characters.append(" ")
            offsets.append(position)
            in_space = True
        else:
            characters.append(character.lower())
            offsets.append(position)
            in_space = False

    while characters and characters[-1] == " ":
        characters.pop()
        offsets.pop()

    return "".join(characters), offsets
