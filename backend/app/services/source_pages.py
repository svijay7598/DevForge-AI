"""Loading a project's document text, once.

Two services need the same thing for different reasons. Extraction reads
pages to find requirements in them; analysis reads them to check that a
finding's quote is really there. Both need every page of every processed
document, in a stable order, with the organisation predicate on each
statement.

It lives here rather than in either service because the *tenant* argument
is the one worth stating once. Per ADR-0008 these reads go through scoped
repositories instead of a single join, so a document id from another tenant
yields nothing rather than yielding rows. That is the kind of property that
rots when it is written twice.
"""

from __future__ import annotations

import uuid

from app.core.logging import get_logger
from app.models.document import Document
from app.models.enums import DocumentStatus
from app.repositories.document_repository import DocumentPageRepository, DocumentRepository
from app.schemas.extraction import SourcePage

logger = get_logger(__name__)

#: Documents read in one pass.
MAX_DOCUMENTS = 200

#: Pages read in one pass. A bound exists because the caller holds these in
#: memory to match against them, and because an unbounded read is an
#: unbounded bill. Exceeded, the caller reports what it covered rather than
#: silently truncating.
MAX_PAGES = 1200


async def readable_documents(
    documents: DocumentRepository, project_id: uuid.UUID, *, limit: int = MAX_DOCUMENTS
) -> list[Document]:
    """Documents whose text has actually been extracted.

    Filtered in SQL rather than in Python so the bound applies to *ready*
    documents: a project with two hundred failed uploads and one good one
    would otherwise fill the page with the failures and return nothing to
    read.
    """
    found = await documents.list_for_project(
        project_id=project_id, status=DocumentStatus.READY.value, limit=limit
    )
    return list(found)


async def load_source_pages(
    documents: DocumentRepository,
    pages: DocumentPageRepository,
    project_id: uuid.UUID,
    *,
    max_pages: int = MAX_PAGES,
) -> list[SourcePage]:
    """Every page of every processed document, ordered by filename then page.

    The order is stable across calls so that two runs over an unchanged
    project read the same text in the same sequence — which is what makes
    "re-run and compare" mean anything.
    """
    loaded: list[SourcePage] = []

    for document in sorted(await readable_documents(documents, project_id), key=_by_filename):
        fidelity = document.pagination_fidelity or "none"
        for page in await pages.list_for_document(document.id):
            if len(loaded) >= max_pages:
                logger.warning(
                    "documents.page_limit_reached",
                    project_id=str(project_id),
                    limit=max_pages,
                )
                return loaded
            loaded.append(
                SourcePage(
                    document_id=document.id,
                    document_filename=document.filename,
                    pagination_fidelity=fidelity,
                    page_number=page.page_number,
                    text=page.text,
                )
            )
    return loaded


def _by_filename(document: Document) -> str:
    return document.filename
