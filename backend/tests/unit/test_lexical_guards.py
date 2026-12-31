"""The lexical store's early returns, pinned by proving no SQL is issued.

An empty query is not an error and not a match -- it is a question with no
terms, which every arm should abstain from. The cheap way to get that wrong
is to fall through and hand ``plainto_tsquery('english', '')`` or a trigram
comparison against ``''`` to Postgres, which costs a scan of a tenant table
to produce nothing.

The session here raises on any use, so these tests fail if a guard is ever
removed rather than merely reporting an empty list that happened to come
back from a real query.
"""

from __future__ import annotations

import uuid

import pytest

from app.vectorstore.lexical import PgLexicalStore

ORG = uuid.UUID(int=1)
PROJECT = uuid.UUID(int=2)


class ExplodingSession:
    """Any database access at all is a failure."""

    async def execute(self, *args: object, **kwargs: object) -> object:
        raise AssertionError("an empty query must never reach the database")

    async def scalars(self, *args: object, **kwargs: object) -> object:
        raise AssertionError("an empty query must never reach the database")


@pytest.fixture
def store() -> PgLexicalStore:
    return PgLexicalStore(ExplodingSession(), organization_id=ORG)  # type: ignore[arg-type]


@pytest.mark.parametrize("query", ["", "   ", "\n\t "])
async def test_full_text_abstains_on_a_blank_query(store: PgLexicalStore, query: str) -> None:
    assert await store.search_fulltext(query=query, project_id=PROJECT) == []


@pytest.mark.parametrize("query", ["", "   ", "\n\t "])
async def test_fuzzy_abstains_on_a_blank_query(store: PgLexicalStore, query: str) -> None:
    assert await store.search_fuzzy(query=query, project_id=PROJECT) == []


@pytest.mark.parametrize("terms", [[], [""], ["  ", "\t"]])
async def test_vocabulary_abstains_when_there_is_nothing_to_repair(
    store: PgLexicalStore, terms: list[str]
) -> None:
    """Reformulation calls this for every unmatched word. A question made
    entirely of stopwords would otherwise scan the corpus for nothing."""
    assert await store.vocabulary(project_id=PROJECT, terms=terms) == {}
