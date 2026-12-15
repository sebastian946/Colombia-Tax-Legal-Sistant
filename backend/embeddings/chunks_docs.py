"""Parse the legal sources in backend/docs (PDF or HTML) into article-level chunks.

Run from backend/ (or run the file directly from any directory: `uv run chunks_docs.py`):
    uv run python -m embeddings.chunks_docs                 # every file in docs/
    uv run python -m embeddings.chunks_docs docs/X.pdf      # only some files

Writes one ArticleData per line to data/chunks.jsonl.

Each source has its own layout, so files are matched to a Source in SOURCES:
  - "articles": codes and statutes split on "ARTICULO N." headers (CST, Estatuto Tributario)
  - "concept_index": numbered DIAN index entries ("12. Summary... / Concepto tributario 008769 del 8 de febrero de 2001")
  - "single": a document with no articles (a DIAN oficio): one entry, split only by size
Files not in SOURCES are parsed as "articles" if headers are found, otherwise as "single".
"""

from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pymupdf

BACKEND_DIR = Path(__file__).resolve().parent.parent

# Run as a plain script (`uv run chunks_docs.py`), Python only puts embeddings/ on the path,
# so `models` cannot be found. Add backend/ so it works from any directory.
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from models.models import ArticleData, DocData  # noqa: E402
DOCS_DIR = BACKEND_DIR / "docs"
OUTPUT_FILE = BACKEND_DIR / "data" / "chunks.jsonl"

MAX_CHARS = 4000  # ~1000 tokens; longer articles are split into parts that share the metadata
SUPPORTED_SUFFIXES = {".pdf", ".html", ".htm", ".xhtml"}

Line = tuple[int, str]  # (page number, text)


# --------------------------------------------------------------------------- sources

@dataclass(frozen=True)
class Source:
    prefix: str                       # id prefix for the chunks
    doc_type: str
    kind: str                         # articles | concept_index | single
    law: str | None = None            # None: taken from each entry (concept_index) or the file name
    date: date | None = None
    title: str | None = None          # only for kind="single"
    noise: tuple[str, ...] = ()       # regexes of whole lines to drop (page headers, footers, links)
    end_marker: str | None = None     # stop reading at the first line that matches
    compiled_noise: tuple[re.Pattern, ...] = field(init=False, repr=False)

    def __post_init__(self):
        object.__setattr__(self, "compiled_noise", tuple(re.compile(p) for p in self.noise))


SOURCES: dict[str, Source] = {
    "CODIGO-SUSTANTIVO-DEL-TRABAJO-DECRETO-LEY-2663-DE-1950-16_10_2014.pdf": Source(
        prefix="cst",
        doc_type="codigo",
        kind="articles",
        law="Decreto Ley 2663 de 1950 (Código Sustantivo del Trabajo)",
        date=date(1950, 8, 5),
        noise=(
            r"^\d{2}/\d{2}/\d{4}$",          # 16/10/2014
            r"^Consulta de la Norma:$",
            r"^https?://",
            r"^\d+/\d+$",                    # 12/171
        ),
        end_marker=r"^COMUNIQUESE Y PUBLIQUESE",
    ),
    "Leyes desde 1992 - Vigencia expresa y control de constitucionalidad [ESTATUTO_TRIBUTARIO].pdf": Source(
        prefix="et",
        doc_type="estatuto",
        kind="articles",
        law="Decreto 624 de 1989 (Estatuto Tributario)",
        date=date(1989, 3, 30),
        noise=(
            r"^\d{1,2}/\d{1,2}/\d{2}, \d{1,2}:\d{2} [AP]M$",
            r"^Leyes desde 1992 - Vigencia expresa",
            r"^www\.secretariasenado\.gov\.co",
            r"^\d+/\d+$",
            # collapsed sections of the web page: only their titles are printed
            r"^(Notas de Vigencia|Notas del Editor|Legislación Anterior|Jurisprudencia Vigencia|"
            r"Jurisprudencia Concordante|Doctrina Concordante|Concordancias|Siguiente|Inicio|Artículo)$",
        ),
        end_marker=r"^requiera autorización expresa",
    ),
    "Conceptos-DIAN.pdf": Source(
        prefix="dian-concepto",
        doc_type="concepto",
        kind="concept_index",
    ),
    "Oficio_54118_de_2013_DIAN.pdf": Source(
        prefix="dian-oficio-54118-2013",
        doc_type="oficio",
        kind="single",
        law="Oficio DIAN 54118 de 2013",
        date=date(2013, 8, 29),
        title="Firma de contador público en declaraciones tributarias. Libros de contabilidad. Prueba contable",
    ),
}


def default_source(path: Path) -> Source:
    prefix = slugify(path.stem)[:40]
    return Source(prefix=prefix, doc_type="documento", kind="articles", law=path.stem)


# --------------------------------------------------------------------------- text helpers

MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
    "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}
_MONTH = "(" + "|".join(MONTHS) + ")"
DATE_DAY_FIRST = re.compile(rf"(\d{{1,2}})\s*[°º]?\s+(?:de\s+)?{_MONTH}\s+(?:(?:de|del)\s+)?(\d{{4}})", re.I)
DATE_MONTH_FIRST = re.compile(rf"{_MONTH}\s+(\d{{1,2}})\s*[°º]?\s+(?:de|del)\s+(\d{{4}})", re.I)


def parse_spanish_date(text: str) -> date | None:
    """'del 28 de abril de 2000', 'de marzo 25 de 2003', '1° julio de 2014', '28 de septiembre 2000' -> date."""
    if m := DATE_DAY_FIRST.search(text):
        day, month, year = int(m[1]), MONTHS[m[2].lower()], int(m[3])
    elif m := DATE_MONTH_FIRST.search(text):
        month, day, year = MONTHS[m[1].lower()], int(m[2]), int(m[3])
    else:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "x"


def reflow(lines: list[str]) -> str:
    """Join PDF visual lines into paragraphs: a line ending in . : or ; closes a paragraph."""
    out = ""
    for line in lines:
        if not out:
            out = line
        elif out.endswith("-") and len(out) > 1 and out[-2].isalpha() and line[:1].islower():
            out = out[:-1] + line                      # hyphenated word: "presta-" + "ción"
        elif out.endswith((".", ":", ";")):
            out += "\n" + line
        else:
            out += " " + line
    return out.strip()


def split_by_size(text: str, max_chars: int) -> list[str]:
    """Pack paragraphs into parts of at most max_chars; split oversized paragraphs on sentences."""
    pieces: list[str] = []
    for para in text.split("\n"):
        if len(para) <= max_chars:
            pieces.append(para)
            continue
        sentence_buf = ""
        for sentence in re.split(r"(?<=[.;])\s+", para):
            while len(sentence) > max_chars:           # no usable sentence boundary
                pieces.append(sentence[:max_chars])
                sentence = sentence[max_chars:]
            if sentence_buf and len(sentence_buf) + 1 + len(sentence) > max_chars:
                pieces.append(sentence_buf)
                sentence_buf = sentence
            else:
                sentence_buf = f"{sentence_buf} {sentence}".strip()
        if sentence_buf:
            pieces.append(sentence_buf)

    parts, buf = [], ""
    for piece in pieces:
        if buf and len(buf) + 1 + len(piece) > max_chars:
            parts.append(buf)
            buf = piece
        else:
            buf = f"{buf}\n{piece}" if buf else piece
    if buf:
        parts.append(buf)
    return parts or [""]


# --------------------------------------------------------------------------- extraction

def extract_lines(path: Path, source: Source) -> list[Line]:
    """Text lines with their page number, without the source's noise lines and after its end marker."""
    end = re.compile(source.end_marker) if source.end_marker else None
    lines: list[Line] = []
    with pymupdf.open(path) as doc:  # MuPDF opens PDF and (X)HTML alike
        for page_no, page in enumerate(doc, start=1):
            for raw in page.get_text().splitlines():
                line = re.sub(r"\s+", " ", raw).strip()
                if not line:
                    continue
                if end and end.search(line):
                    return lines
                if any(p.search(line) for p in source.compiled_noise):
                    continue
                lines.append((page_no, line))
    return lines


# --------------------------------------------------------------------------- articles

ARTICLE_RE = re.compile(
    r"^ART[IÍ]CULOS?\s*"
    r"(?P<num>\d+[oº°]?(?:\s*-\s*[A-Z0-9]+)?)?"
    r"\s*(?P<sep>\.|\s|$)(?P<rest>.*)$"
)
LONE_ARTICLE_RE = re.compile(r"^ART[IÍ]CULOS?$")
LONE_NUMBER_RE = re.compile(r"^\d+[oº°]?(?:-[A-Z0-9]+)?\.?$")
HEADING_RE = re.compile(r"^(?P<level>LIBRO|PARTE|T[IÍ]TULO|CAP[IÍ]TULO)\s+[A-ZÁÉÍÓÚ0-9]+\.?$")
HEADING_LEVELS = {"LIBRO": 0, "PARTE": 1, "TITULO": 2, "TÍTULO": 2, "CAPITULO": 3, "CAPÍTULO": 3}
HISTORY_RE = re.compile(r"^Texto (original|anterior|modificado|vigente antes)\b", re.I)
TITLE_RE = re.compile(r"^(?P<title>[^a-zñáéíóúü]*?[A-ZÑÁÉÍÓÚ][^a-zñáéíóúü]*?)\.(?:\s|$)")
MAX_ARTICLE_GAP = 60  # a header that jumps further than this is a quotation, not the next article


def normalize_article_number(raw: str | None) -> str | None:
    if not raw:
        return None
    num = re.sub(r"\s+", "", raw)
    return re.sub(r"^(\d+)[oº°]", r"\1", num)        # "1o" -> "1", "97-A" stays


def article_key(number: str) -> tuple[int, int, str]:
    """Sort key for "12" < "12-1" < "12-2" < "13" and "97" < "97-A"."""
    m = re.match(r"(\d+)(?:-(\w+))?", number)
    suffix = m[2] or ""
    return int(m[1]), int(suffix) if suffix.isdigit() else 0, "" if suffix.isdigit() else suffix


def merge_split_headers(lines: list[Line]) -> list[Line]:
    """Some pages print 'ARTICULO' and its number on separate lines; put them back together."""
    out: list[Line] = []
    i = 0
    while i < len(lines):
        page, text = lines[i]
        if LONE_ARTICLE_RE.match(text) and i + 1 < len(lines) and LONE_NUMBER_RE.match(lines[i + 1][1]):
            out.append((page, f"{text} {lines[i + 1][1]}"))
            i += 2
            continue
        out.append((page, text))
        i += 1
    return out


def is_new_article(number: str | None, last_key, in_history: bool, previous: str, following: str) -> bool:
    """Tell a real article header from a quoted one (earlier wording, or an article of another law)."""
    if HISTORY_RE.match(previous):           # "Texto anterior:" followed by the old "ARTICULO 23. ..."
        return False
    if number is None:                       # unnumbered articles added by later laws ("ARTICULO. TITLE.")
        return not in_history or bool(re.search(r"adicionad", following, re.I))
    if last_key is None:
        return True
    key = article_key(number)
    if key[0] > last_key[0] + MAX_ARTICLE_GAP:
        return False
    return key > last_key if in_history else key >= last_key


@dataclass
class RawArticle:
    number: str | None
    page: int
    section: str | None
    lines: list[str]


def split_articles(lines: list[Line]) -> tuple[list[RawArticle], list[str]]:
    """Group lines under article headers. Returns the articles and the headers rejected as quotations."""
    articles: list[RawArticle] = []
    rejected: list[str] = []
    headings: dict[int, str] = {}
    last_key: tuple[int, int, str] | None = None
    in_history = False  # the current article already quoted an earlier wording ("Texto anterior:")
    lines = merge_split_headers(lines)

    i = 0
    while i < len(lines):
        page, text = lines[i]

        if m := HEADING_RE.match(text):
            # Heading such as "CAPITULO V." followed by its name in capitals on the next line(s).
            name_parts = [text.rstrip(".")]
            j = i + 1
            while (j < len(lines) and j - i <= 3 and not re.search(r"[a-zñáéíóú]", lines[j][1])
                   and not ARTICLE_RE.match(lines[j][1]) and not HEADING_RE.match(lines[j][1])):
                name_parts.append(lines[j][1].rstrip("."))
                if lines[j][1].endswith("."):
                    j += 1
                    break
                j += 1
            level = HEADING_LEVELS[m["level"]]
            headings = {k: v for k, v in headings.items() if k < level}
            label, name = name_parts[0], " ".join(name_parts[1:])
            headings[level] = f"{label}. {name}" if name else label
            i = j
            continue

        m = ARTICLE_RE.match(text)
        if m and (m["num"] or m["sep"] == "."):
            number = normalize_article_number(m["num"])
            following = f"{m['rest']} {lines[i + 1][1] if i + 1 < len(lines) else ''}"
            if is_new_article(number, last_key, in_history, previous=lines[i - 1][1] if i else "", following=following):
                if number:
                    last_key = article_key(number)
                in_history = False
                section = " > ".join(headings[k] for k in sorted(headings)) or None
                articles.append(RawArticle(number or "s/n", page, section, [m["rest"].strip()]))
                i += 1
                continue
            rejected.append(f"p{page}: {text[:70]}")

        if articles:
            articles[-1].lines.append(text)
            in_history = in_history or bool(HISTORY_RE.match(text))
        i += 1

    for art in articles:
        art.lines = [line for line in art.lines if line]
    return articles, rejected


def parse_articles(path: Path, source: Source, max_chars: int) -> tuple[list[ArticleData], dict]:
    lines = extract_lines(path, source)
    raw_articles, rejected = split_articles(lines)
    law = source.law or path.stem

    chunks: list[ArticleData] = []
    seen_ids: dict[str, int] = {}
    for art in raw_articles:
        # Earlier wording quoted after the current text ("Texto original del Decreto 2351 de 1965: ...").
        current, history = art.lines, []
        for idx, line in enumerate(art.lines):
            if HISTORY_RE.match(line):
                current, history = art.lines[:idx], art.lines[idx:]
                break

        body = reflow(current)
        title = None
        if m := TITLE_RE.match(body.replace("\n", " ")):
            title = re.sub(r"\s+", " ", m["title"]).strip()
            body = body[m.end():].strip()  # replacing \n with a space keeps the offsets valid

        base_id = f"{source.prefix}-art-{slugify(art.number)}"
        seen_ids[base_id] = seen_ids.get(base_id, 0) + 1
        if seen_ids[base_id] > 1:
            base_id += f"-{seen_ids[base_id]}"

        parts = split_by_size(body, max_chars)
        for idx, part in enumerate(parts):
            chunks.append(ArticleData(
                id=f"{base_id}-p{idx}",
                doc_type=source.doc_type,
                law=law,
                article=art.number,
                title=title,
                section=art.section,
                text=part,
                historical_text=(reflow(history) or None) if idx == 0 else None,
                date=source.date,
                source=path.name,
                page=art.page,
                chunk_index=idx,
                chunk_count=len(parts),
            ))

    numbers = [a.number for a in raw_articles]
    stats = {"articles": len(raw_articles), "chunks": len(chunks), "rejected_headers": rejected,
             "missing_numbers": missing_numbers(numbers)}
    return chunks, stats


def missing_numbers(numbers: list[str]) -> list[int]:
    found = {int(m[0]) for n in numbers if (m := re.match(r"\d+", n))}
    if not found:
        return []
    return [n for n in range(min(found), max(found) + 1) if n not in found]


# --------------------------------------------------------------------------- DIAN concept index

MAX_ENTRY_GAP = 5
ENTRY_RE = re.compile(r"^(?P<n>\d{1,4})\.\s*(?P<rest>[^\d\s].*)$")  # "12. Tema" and "810.Tema"
REFERENCE_RE = re.compile(
    r"^(?P<kind>(?:Concepto|Oficio)(?:\s+[a-záéíóú]+){0,4})\s+(?:No\.?\s*)?(?P<number>\d{2,})\b(?P<rest>.*)$",
    re.I,
)


def parse_concept_index(path: Path, source: Source, max_chars: int) -> tuple[list[ArticleData], dict]:
    lines = extract_lines(path, source)
    entries: list[dict] = []
    current: dict | None = None
    last_n = 0

    for page, text in lines:
        # entries are numbered in order; the source skips a few numbers (e.g. 919)
        if (m := ENTRY_RE.match(text)) and last_n < int(m["n"]) <= last_n + MAX_ENTRY_GAP:
            last_n = int(m["n"])
            current = {"n": last_n, "page": page, "summary": [m["rest"]], "ref": None}
            entries.append(current)
        elif current is None:
            continue
        elif current["ref"] is None and (m := REFERENCE_RE.match(text)):
            current["ref"] = m
        elif current["ref"] is None:
            current["summary"].append(text)

    chunks: list[ArticleData] = []
    for entry in entries:
        summary = reflow(entry["summary"])
        ref = entry["ref"]
        if ref:
            kind = re.sub(r"\s+", " ", ref["kind"]).capitalize()
            year = re.search(r"\b(19|20)\d{2}\b", ref["rest"])
            law = f"{kind} DIAN {ref['number']}" + (f" de {year[0]}" if year else "")
            when = parse_spanish_date(ref["rest"])
        else:
            law, when = f"DIAN (índice de conceptos, entrada {entry['n']})", None
        title = summary.split(". ")[0].rstrip(".")
        for idx, part in enumerate(parts := split_by_size(summary, max_chars)):
            chunks.append(ArticleData(
                id=f"{source.prefix}-{entry['n']}-p{idx}",
                doc_type=source.doc_type,
                law=law,
                article=None,
                title=title,
                text=part,
                date=when,
                source=path.name,
                page=entry["page"],
                chunk_index=idx,
                chunk_count=len(parts),
            ))

    stats = {"articles": len(entries), "chunks": len(chunks),
             "without_reference": [e["n"] for e in entries if e["ref"] is None],
             "without_date": sum(1 for c in chunks if c.date is None)}
    return chunks, stats


# --------------------------------------------------------------------------- whole document

def parse_single(path: Path, source: Source, max_chars: int) -> tuple[list[ArticleData], dict]:
    lines = extract_lines(path, source)
    text = reflow([t for _, t in lines])
    parts = split_by_size(text, max_chars)
    chunks = [
        ArticleData(
            id=f"{source.prefix}-p{idx}",
            doc_type=source.doc_type,
            law=source.law or path.stem,
            title=source.title,
            text=part,
            date=source.date,
            source=path.name,
            page=lines[0][0] if lines else None,
            chunk_index=idx,
            chunk_count=len(parts),
        )
        for idx, part in enumerate(parts)
    ]
    return chunks, {"articles": 1, "chunks": len(chunks)}


# --------------------------------------------------------------------------- entry points

PARSERS = {"articles": parse_articles, "concept_index": parse_concept_index, "single": parse_single}


def parse_document(path: Path, max_chars: int = MAX_CHARS) -> tuple[DocData, dict]:
    source = SOURCES.get(path.name) or default_source(path)
    chunks, stats = PARSERS[source.kind](path, source, max_chars)
    if not chunks and source.kind == "articles":  # unknown file without article headers
        chunks, stats = parse_single(path, source, max_chars)
    doc = DocData(doc=path.name, law=source.law or path.stem, date=source.date, articles=chunks)
    return doc, stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", type=Path, help="files to parse (default: every file in docs/)")
    parser.add_argument("--out", type=Path, default=OUTPUT_FILE)
    parser.add_argument("--max-chars", type=int, default=MAX_CHARS)
    args = parser.parse_args()

    files = args.files or sorted(p for p in DOCS_DIR.iterdir() if p.suffix.lower() in SUPPORTED_SUFFIXES)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with args.out.open("w", encoding="utf-8") as fh:
        for path in files:
            doc, stats = parse_document(path, args.max_chars)
            for chunk in doc.articles:
                fh.write(chunk.model_dump_json() + "\n")
            total += len(doc.articles)
            print(f"{path.name}: {stats['articles']} entries -> {stats['chunks']} chunks")
            for key in ("missing_numbers", "rejected_headers", "without_reference"):
                if stats.get(key):
                    print(f"  {key} ({len(stats[key])}): {stats[key][:15]}")
            if stats.get("without_date"):
                print(f"  without_date: {stats['without_date']}")
    print(f"{total} chunks written to {args.out}")


if __name__ == "__main__":
    main()
