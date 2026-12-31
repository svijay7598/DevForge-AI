"""DOCX extraction via python-docx.

**A .docx file does not contain pages.** Word computes pagination at render
time from the fonts, paper size and printer metrics on the machine doing the
rendering; the file itself stores a flat stream of paragraphs. Any library
claiming to give you "the page number of this paragraph" is either rendering
the document or guessing.

So this extractor does not pretend. It splits on the page breaks the author
inserted explicitly, numbers the resulting blocks, and labels the result
``APPROXIMATE``. A document with no explicit breaks is one block — which is
honest, where "about 14 pages, probably" would not be.

Tables are included because requirements documents put half their content in
them. Cells are joined with tabs so a row stays one line.
"""

from __future__ import annotations

import io

import docx
from docx.document import Document as DocxDocument
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.models.enums import PaginationFidelity
from app.rag.extraction.base import (
    ExtractedDocument,
    ExtractedPage,
    ExtractionError,
)

INTERESTING_METADATA = ("title", "author", "subject")


class DocxExtractor:
    def extract(self, data: bytes) -> ExtractedDocument:
        try:
            document = docx.Document(io.BytesIO(data))
        except Exception as exc:
            raise ExtractionError(f"The Word document could not be opened: {exc}") from exc

        blocks: list[list[str]] = [[]]
        for element in self._iter_body(document):
            if isinstance(element, Table):
                blocks[-1].append(self._table_text(element))
                continue
            if self._starts_new_page(element):
                blocks.append([])
            text = element.text.strip()
            if text:
                blocks[-1].append(text)

        pages = [
            ExtractedPage(page_number=index + 1, text="\n".join(lines).strip())
            for index, lines in enumerate(blocks)
        ]
        # A trailing break leaves an empty final block that corresponds to no
        # content at all. Unlike a blank PDF page, it is an artefact of our
        # own splitting, so dropping it renumbers nothing a reader can see.
        while len(pages) > 1 and pages[-1].is_empty:
            pages.pop()

        return ExtractedDocument(
            pages=pages,
            pagination=PaginationFidelity.APPROXIMATE,
            metadata=self._metadata(document),
        )

    @staticmethod
    def _iter_body(document: DocxDocument) -> list[Paragraph | Table]:
        """Paragraphs and tables in document order.

        ``document.paragraphs`` and ``document.tables`` are two separate
        lists, so reading them in sequence would move every table to the end
        and scramble the reading order.
        """
        body = document.element.body
        items: list[Paragraph | Table] = []
        for child in body.iterchildren():
            if child.tag == qn("w:p"):
                items.append(Paragraph(child, document))
            elif child.tag == qn("w:tbl"):
                items.append(Table(child, document))
        return items

    @staticmethod
    def _starts_new_page(paragraph: Paragraph) -> bool:
        """True if the author put an explicit page break on this paragraph.

        Covers both forms Word emits: a ``<w:br w:type="page"/>`` inside a
        run, and a paragraph-level ``pageBreakBefore`` property.
        """
        element = paragraph._p  # noqa: SLF001 - python-docx exposes no public accessor
        for br in element.iter(qn("w:br")):
            if br.get(qn("w:type")) == "page":
                return True
        return any(element.iter(qn("w:pageBreakBefore")))

    @staticmethod
    def _table_text(table: Table) -> str:
        rows = []
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            if any(cells):
                rows.append("\t".join(cells))
        return "\n".join(rows)

    @staticmethod
    def _metadata(document: DocxDocument) -> dict[str, str]:
        properties = document.core_properties
        values = {
            "title": properties.title,
            "author": properties.author,
            "subject": properties.subject,
        }
        return {k: str(v) for k, v in values.items() if k in INTERESTING_METADATA and v}
