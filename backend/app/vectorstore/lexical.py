"""Keyword and fuzzy search over ``document_chunks``.

The vector index in :mod:`app.vectorstore.pgvector` matches *meaning*. These
two arms match *letters*, and they exist because meaning-matching has blind
spots that are easy to demonstrate rather than merely assert. Measured against
a real seven-document corpus while this was designed:

======================  ==========  ==================  ==================
query                   vector      full text           ``word_similarity``
======================  ==========  ==================  ==================
``system requirements`` works       0.033, ranks BRD    --
``sytem``               works       **no such lexeme**  **0.737**
``REQ-010``             weak        strong, exact       0.5, undiscriminating
======================  ==========  ==================  ==================

Read the rows, not the averages. Full-text is precise on identifiers and has
nothing to say about a misspelled word, because a typo is simply not a
lexeme the corpus contains. Trigram survives the typo and cannot tell
``REQ-010`` from ``REQ-013``. Vector handles both of those and misses exact
tokens. No single arm dominates, which is the entire argument for running
them together and fusing by *rank* rather than by score -- scores from these
three scales are not comparable, and an arm that returns nothing must
contribute nothing rather than drag the others down.

The tenant rule from ``pgvector.py`` applies here unchanged and for the same
reason: ``organization_id`` and ``project_id`` are predicates on the same
statement as the ranking, never a filter applied afterwards. This module adds
two new SQL paths into tenant data, which makes it the largest isolation
surface introduced by Phase 5.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Float, Text, cast, func, select
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.models.document import Document
from app.models.rag import DocumentChunk
from app.vectorstore.pgvector import RetrievedChunk

#: The text search configuration. ``english`` applies stemming and drops
#: stopwords, which is what makes "requirements" match "requirement". The
#: corpus is English-language requirement documents; a deployment with
#: another corpus would need this to become a setting rather than a constant.
_FTS_CONFIG = "english"

logger = get_logger(__name__)


def _any_term_query(text: str) -> ColumnElement[Any]:
    """A tsquery matching *any* of the question's lexemes, not all of them.

    ``plainto_tsquery`` ANDs every term it produces, which makes it a filter
    rather than a search. Asked "What does REQ-010 say?" against a corpus
    that plainly contains REQ-010, it matched **nothing at all** -- because
    no chunk also contains the word "say". Measured on the real fixture:

    ==========================  =========================================
    ``plainto_tsquery`` (AND)   0 rows, every chunk
    OR-ed, ``ts_rank_cd``       the chunk holding REQ-010 ranks first
    ==========================  =========================================

    An arm that abstains on every natural-language question contributes
    nothing to fusion, which defeats the point of having it. Rank-based
    fusion is what makes OR-ing safe: a loose match earns a poor rank and
    is outvoted, where under AND it never appeared at all.

    ``plainto_tsquery`` still does the sanitising. It strips every operator
    and quote it is given -- ``'drop table users; --'`` becomes
    ``'drop' & 'tabl' & 'user'`` -- and it only ever emits ``&``. Rewriting
    that one operator in its *output* therefore cannot inject anything; the
    user's text never reaches the parser as syntax.
    """
    return cast(
        func.replace(cast(func.plainto_tsquery(_FTS_CONFIG, text), Text), "&", "|"),
        TSQUERY,
    )


class PgLexicalStore:
    """Keyword and fuzzy retrieval, scoped to one organisation."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        organization_id: uuid.UUID,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.organization_id = organization_id
        self.settings = settings or get_settings()

    async def search_fulltext(
        self,
        *,
        query: str,
        project_id: uuid.UUID,
        top_k: int | None = None,
        document_ids: Sequence[uuid.UUID] | None = None,
    ) -> list[RetrievedChunk]:
        """Chunks matching the query's lexemes, best rank first.

        Matches a chunk sharing *any* lexeme with the question and ranks by
        ``ts_rank_cd``, so a chunk carrying more of the question's terms,
        closer together, comes first. See :func:`_any_term_query` for why
        this is not ``plainto_tsquery`` alone.

        Returns an empty list when nothing matches, which is ordinary -- a
        question phrased entirely in words the documents do not use shares
        no lexemes with anything. The fusion step is built to treat that as
        "this arm abstained", not as evidence of anything.
        """
        text = query.strip()
        if not text:
            return []

        tsquery = _any_term_query(text)
        rank = func.ts_rank_cd(DocumentChunk.text_search, tsquery).label("rank")

        stmt = (
            select(DocumentChunk, Document.filename, rank)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(DocumentChunk.organization_id == self.organization_id)
            .where(DocumentChunk.project_id == project_id)
            .where(Document.deleted_at.is_(None))
            .where(DocumentChunk.text_search.op("@@")(tsquery))
            .order_by(rank.desc())
            .limit(self._limit(top_k))
        )
        if document_ids:
            stmt = stmt.where(DocumentChunk.document_id.in_(list(document_ids)))

        result = await self.session.execute(stmt)
        return [
            self._to_chunk(chunk, filename, source="keyword", score=float(score))
            for chunk, filename, score in result.all()
        ]

    async def search_fuzzy(
        self,
        *,
        query: str,
        project_id: uuid.UUID,
        top_k: int | None = None,
        document_ids: Sequence[uuid.UUID] | None = None,
        min_similarity: float | None = None,
    ) -> list[RetrievedChunk]:
        """Chunks containing a run of words close to the query, by trigram.

        ``word_similarity(query, text)`` rather than ``similarity``: the
        latter compares the whole of both strings, so a thirty-character
        question scored against a thousand-character chunk is always near
        zero regardless of how well it matches. ``word_similarity`` scores
        the best-matching extent inside the chunk, which is the question
        actually being asked.
        """
        text = query.strip()
        if not text:
            return []

        threshold = (
            min_similarity
            if min_similarity is not None
            else self.settings.retrieval_fuzzy_min_similarity
        )
        # Cast so the comparison and the ordering use the same expression and
        # Postgres can reuse it rather than computing the similarity twice.
        score = func.word_similarity(text, DocumentChunk.text).cast(Float).label("word_sim")

        stmt = (
            select(DocumentChunk, Document.filename, score)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(DocumentChunk.organization_id == self.organization_id)
            .where(DocumentChunk.project_id == project_id)
            .where(Document.deleted_at.is_(None))
            .where(score > threshold)
            .order_by(score.desc())
            .limit(self._limit(top_k))
        )
        if document_ids:
            stmt = stmt.where(DocumentChunk.document_id.in_(list(document_ids)))

        result = await self.session.execute(stmt)
        return [
            self._to_chunk(chunk, filename, source="fuzzy", score=float(row_score))
            for chunk, filename, row_score in result.all()
        ]

    async def vocabulary(self, *, project_id: uuid.UUID, terms: Sequence[str]) -> dict[str, str]:
        """Closest corpus word to each term, for the terms that have one.

        This is what repairs a typo without a model and without a dictionary:
        every replacement is drawn from the project's own text, so it can
        only ever suggest a word the documents actually contain. A
        spell-checker would cheerfully "correct" a product name or an
        acronym into an ordinary English word and the user would get a
        confident answer to a question they did not ask.

        One statement for all the terms, not one per term. Splitting every
        chunk into words is a scan, and doing that once per word of the
        question turned a rare path into an expensive one.
        """
        wanted = [t.strip().lower() for t in terms if t and t.strip()]
        if not wanted:
            return {}

        # Bound parameters throughout -- nothing from the question is
        # interpolated into SQL. ``corpus`` is materialised once and joined
        # against, rather than recomputed per term.
        stmt = sql_text(
            """
            WITH corpus AS (
                SELECT DISTINCT word
                FROM document_chunks c,
                     LATERAL unnest(
                         regexp_split_to_array(lower(c.text), '[^a-z0-9_-]+')
                     ) AS word
                WHERE c.organization_id = :org_id
                  AND c.project_id = :project_id
                  AND length(word) > 2
            ),
            targets AS (SELECT unnest(CAST(:terms AS text[])) AS term)
            SELECT DISTINCT ON (t.term) t.term, c.word
            FROM targets t
            JOIN corpus c ON similarity(c.word, t.term) > :floor
            ORDER BY t.term, similarity(c.word, t.term) DESC, c.word
            """
        )
        result = await self.session.execute(
            stmt,
            {
                "org_id": self.organization_id,
                "project_id": project_id,
                "terms": wanted,
                "floor": self.settings.retrieval_vocabulary_min_similarity,
            },
        )
        return {str(term): str(word) for term, word in result.all()}

    # ------------------------------------------------------------- internals

    def _limit(self, top_k: int | None) -> int:
        """How many candidates an arm may return.

        Deliberately larger than the final answer's ``top_k``: fusion can only
        promote a chunk that some arm surfaced, so each arm has to reach
        further down than the result it is feeding. This is what
        ``retrieval_candidate_multiplier`` was declared for in Phase 4.
        """
        base = top_k if top_k is not None else self.settings.retrieval_top_k
        return max(1, base * self.settings.retrieval_candidate_multiplier)

    def _to_chunk(
        self, chunk: DocumentChunk, filename: str, *, source: str, score: float
    ) -> RetrievedChunk:
        return RetrievedChunk(
            chunk_id=chunk.id,
            document_id=chunk.document_id,
            document_filename=filename,
            chunk_index=chunk.chunk_index,
            text=chunk.text,
            page_start=chunk.page_start,
            page_end=chunk.page_end,
            pagination_fidelity=chunk.pagination_fidelity,
            embedding_model=chunk.embedding_model,
            # No distance: this chunk never went near the vector index.
            distance=None,
            sources=(source,),
            score=score,
        )
