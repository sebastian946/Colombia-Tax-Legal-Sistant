from pydantic import BaseModel
from typing import List
from datetime import date


# Embeddings Models

class ArticleData(BaseModel):
    article: str
    title: str
    text: str
    font: str
    date: date


class DocData(BaseModel):
    doc: str
    article: List[ArticleData]
    