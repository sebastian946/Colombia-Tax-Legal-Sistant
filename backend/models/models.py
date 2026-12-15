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


class DocData(BaseModel):
    doc: str
    law: str
    date: Optional[dt.date] = None
    articles: List[ArticleData]
