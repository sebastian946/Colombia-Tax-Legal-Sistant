import datetime as dt
from typing import List, Optional

from pydantic import BaseModel


# Embeddings Models

class ArticleData(BaseModel):
    """One chunk ready to embed: an article (or a part of a long one) plus its metadata."""

    id: str                                # stable id, e.g. "cst-art-64-p0"
    doc_type: str                          # codigo | estatuto | concepto | oficio | documento
    law: str                               # e.g. "Decreto Ley 2663 de 1950 (Código Sustantivo del Trabajo)"
    article: Optional[str] = None          # article number as written ("64", "97-A", "s/n") or concept number
    title: Optional[str] = None            # article heading, e.g. "TERMINACION UNILATERAL DEL CONTRATO SIN JUSTA CAUSA"
    section: Optional[str] = None          # hierarchy, e.g. "TITULO I > CAPITULO VI"
    text: str                              # current text of the article (this part)
    historical_text: Optional[str] = None  # earlier wording quoted by the source ("Texto original de ...")
    date: Optional[dt.date] = None         # date of the law, concept or oficio
    source: str                            # source file name
    page: Optional[int] = None             # first page of the article in the source
    chunk_index: int = 0                   # part number when a long article is split
    chunk_count: int = 1


class ReferenceEdge(BaseModel):
    """A reference from one article (or concept) to another norm, found in its text."""

    source_id: str                         # article node id: the chunk id without "-pN", e.g. "cst-art-64"
    source_law: str
    source_article: Optional[str] = None
    relation: str                          # see graph.references.RELATIONS
    target_law: Optional[str] = None       # normalized, e.g. "Ley 789 de 2002", "Sentencia C-401 de 2005"
    target_article: Optional[str] = None   # e.g. "28", "356-2"; None when the whole norm is cited
    target_id: Optional[str] = None        # node id when the target article is in our corpus, e.g. "et-art-356-2"
    evidence: str                          # the text the edge was extracted from
    in_history: bool = False               # found in historical_text (an earlier wording), not the current text


class DocData(BaseModel):
    doc: str
    law: str
    date: Optional[dt.date] = None
    articles: List[ArticleData]
