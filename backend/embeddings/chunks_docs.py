from pathlib import Path

import pymupdf
import pymupdf4llm

DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"

doc = pymupdf.open(DOCS_DIR / "Leyes desde 1992 - Vigencia expresa y control de constitucionalidad [ESTATUTO_TRIBUTARIO].pdf")
md = pymupdf4llm.to_markdown(doc)
# print(len(doc))
# page = doc[3]
# print(page.get_text())
print(md)

def get_data_article():
    pass