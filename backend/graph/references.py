"""Extract references between articles ("modificado por", "ver artículo") into a list of edges.

Run from backend/ after embeddings.chunks_docs:
    uv run python -m graph.references        # data/chunks.jsonl -> data/edges.jsonl

Each edge goes from an article (the chunk id without "-pN", e.g. "cst-art-64") to a norm:
  - amendments:  "Modificado por el art. 28, Ley 789 de 2002"         -> modificado_por  Ley 789 de 2002, art. 28
  - rulings:     "declarado INEXEQUIBLE ... Sentencia C-665 de 1998"   -> inexequible_por Sentencia C-665 de 1998
  - compilation: "<Fuente original compilada: D. 2053/74 Art. 1o.>"    -> fuente          Decreto 2053 de 1974, art. 1
  - mentions:    "Ver el art. 161", "el artículo 206 del E. T."        -> ver / referencia
When the target article belongs to our corpus, target_id holds its node id, so the graph can link the two articles.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Iterable

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:  # allow `uv run references.py` from this folder
    sys.path.insert(0, str(BACKEND_DIR))

from embeddings.chunks_docs import SOURCES, slugify  # noqa: E402
from models.models import ArticleData, ReferenceEdge  # noqa: E402

CHUNKS_FILE = BACKEND_DIR / "data" / "chunks.jsonl"
EDGES_FILE = BACKEND_DIR / "data" / "edges.jsonl"

RELATIONS = {
    "modificado_por": "the article was modified by the target",
    "subrogado_por": "the article was replaced (subrogated) by the target",
    "adicionado_por": "the article, or a part of it, was added by the target",
    "derogado_por": "the article was repealed by the target",
    "sustituido_por": "the article was substituted by the target",
    "reglamentado_por": "the target (usually a decree) regulates the article",
    "exequible_por": "the Constitutional Court upheld the article (or part of it) in the target ruling",
    "inexequible_por": "the Constitutional Court struck down the article (or part of it) in the target ruling",
    "fuente": "the Estatuto Tributario compiled the article from the target",
    "ver": "the text says to see the target ('Ver el artículo ...')",
    "referencia": "the text mentions the target article",
}
AMENDMENT_RELATIONS = {
    "modificad": "modificado_por",
    "subrogad": "subrogado_por",
    "adicionad": "adicionado_por",
    "derogad": "derogado_por",
    "sustituid": "sustituido_por",
    "reglamentad": "reglamentado_por",
}

# --------------------------------------------------------------------------- norms (laws, decrees, rulings)

LAW_RE = re.compile(
    r"(?P<kind>(?i:ley|decreto(?:[\s-]+(?:ley|legislativo|extraordinario|reglamentario|nacional))?"
    r"|resoluci[oó]n|acto\s+legislativo|sentencia))"
    r"\s+(?:(?i:no)\.?\s*)?(?P<num>(?:[CT]U?\s*-\s*)?\d[\d.]*?)[ªº°o]?\s*(?i:de|del)\s*(?P<year>\d{4})\b"
)
SHORT_LAW_RE = re.compile(r"(?P<kind>[LD])\.\s*(?P<num>\d+)\s*/\s*(?P<year>\d{2,4})\b")  # "D. 2053/74"
NAMED_LAWS = [
    (re.compile(r"Estatuto\s+Tributario|E\.\s?T\.", re.I), "et"),
    (re.compile(r"C[oó]digo\s+Sustantivo\s+del\s+Trabajo|C\.\s?S\.\s?T\.", re.I), "cst"),
    (re.compile(r"C[oó]digo\s+Civil", re.I), "Código Civil"),
    (re.compile(r"C[oó]digo\s+Penal", re.I), "Código Penal"),
    (re.compile(r"C[oó]digo\s+de\s+Comercio", re.I), "Código de Comercio"),
    (re.compile(r"Constituci[oó]n\s+Pol[ií]tica", re.I), "Constitución Política"),
]
SELF_LAW_RE = re.compile(r"(?:la\s+)?(?:presente|este|esta)\s+(?:Estatuto|C[oó]digo|ley|decreto)\b", re.I)
# ", del" / "de la" / ", siguientes y concordantes de la" between an article number and its law
CONNECTOR_RE = re.compile(
    r"\s*[,.]?\s*(?:(?:y\s+)?(?:siguientes|concordantes)(?:\s+y\s+concordantes)?\s*,?\s+)?"
    r"(?:(?:del|de\s+la|de\s+el|de)\s+)?",
    re.I,
)


def normalize_law(kind: str, num: str, year: str) -> str:
    """('Decreto Nacional', '089', '2014') -> 'Decreto 89 de 2014'; laws in our corpus get their corpus name."""
    kind = kind.lower()
    if len(year) == 2:  # "D. 2053/74": compiled norms are all from the 20th century
        year = f"19{year}"
    if kind.startswith("sentencia"):
        return f"Sentencia {re.sub(r'\s+', '', num).upper()} de {year}"
    if kind.startswith(("ley", "l")):
        kind = "Ley"
    elif kind.startswith(("decreto", "d")):
        kind = "Decreto"
    elif kind.startswith("resoluci"):
        kind = "Resolución"
    else:
        kind = "Acto Legislativo"
    digits = num.replace(".", "")
    name = f"{kind} {int(digits) if digits.isdigit() else digits} de {year}"
    return CORPUS_LAWS.get(name, name)


def _corpus_laws() -> dict[str, str]:
    """Map 'Decreto 2663 de 1950' to the law name the chunks use, so edges point to the same node."""
    laws = {}
    for source in SOURCES.values():
        if source.law and (m := LAW_RE.search(source.law)):
            kind = "Decreto" if m["kind"].lower().startswith("decreto") else "Ley"
            laws[f"{kind} {int(m['num'])} de {m['year']}"] = source.law
    return laws


CORPUS_LAWS = _corpus_laws()
LAW_BY_PREFIX = {s.prefix: s.law for s in SOURCES.values() if s.law}
PREFIX_BY_LAW = {s.law: s.prefix for s in SOURCES.values() if s.law and s.kind == "articles"}


def match_law_at(text: str, pos: int, source_law: str) -> tuple[str, int] | None:
    """A norm cited right at text[pos:], after an optional ', del / de la' connector: (law, end) or None."""
    start = CONNECTOR_RE.match(text, pos).end()
    if m := LAW_RE.match(text, start):
        return normalize_law(m["kind"], m["num"], m["year"]), m.end()
    if m := SHORT_LAW_RE.match(text, start):
        return normalize_law(m["kind"], m["num"], m["year"]), m.end()
    for pattern, name in NAMED_LAWS:
        if m := pattern.match(text, start):
            return LAW_BY_PREFIX.get(name, name), m.end()
    if m := SELF_LAW_RE.match(text, start):
        return source_law, m.end()
    return None


def find_laws(text: str, source_law: str) -> list[str]:
    """Every norm cited anywhere in text, in order."""
    return [law for _, _, law in find_laws_with_pos(text, source_law)]


def find_laws_with_pos(text: str, source_law: str) -> list[tuple[int, int, str]]:
    """Every norm cited anywhere in text as (start, end, law), in order."""
    found: list[tuple[int, int, str]] = []
    for m in LAW_RE.finditer(text):
        found.append((m.start(), m.end(), normalize_law(m["kind"], m["num"], m["year"])))
    for m in SHORT_LAW_RE.finditer(text):
        found.append((m.start(), m.end(), normalize_law(m["kind"], m["num"], m["year"])))
    for pattern, name in NAMED_LAWS:
        found += [(m.start(), m.end(), LAW_BY_PREFIX.get(name, name)) for m in pattern.finditer(text)]
    found += [(m.start(), m.end(), source_law) for m in SELF_LAW_RE.finditer(text)]
    return sorted(found)


def trim_citation(cite: str, source_law: str) -> str:
    """Cut an amendment citation after its last norm.

    'el art. 28, Ley 789 de 2002 ... artículo 65' -> 'el art. 28, Ley 789 de 2002', but a list such as
    'el artículo 35 de la Ley 3ª de 1991, el parágrafo 2° del artículo 67 de la Ley 388 de 1997' is kept whole.
    """
    laws = find_laws_with_pos(cite, source_law)
    if not laws:
        return cite
    end = laws[0][1]
    for start, law_end, _ in laws[1:]:
        gap = cite[end:start]
        if start < end:
            continue
        if len(gap) > 80 or not re.match(r"\s*(?:,|;|\by\b|\be\b)", gap):
            break
        end = law_end
    return cite[:end]


# --------------------------------------------------------------------------- articles

ART_NUM = r"\d+[oº°]?(?:-\d+|-[A-Z]\b)?"
ARTICLES_RE = re.compile(
    rf"\b(?P<word>(?i:art[íi]culos?|arts?\.))\s*(?P<list>{ART_NUM}(?:\s*(?:,|\by\b|\be\b)\s*{ART_NUM})*)"
)


def article_numbers(article_list: str) -> list[str]:
    """'30, 31, 32 y 41' -> ['30', '31', '32', '41']; '1o.' -> ['1']; '356-2' and '97-A' stay."""
    return re.findall(r"\d+(?:-\d+|-[A-Z]\b)?", re.sub(r"(\d)[oº°]", r"\1", article_list))


# --------------------------------------------------------------------------- patterns with a relation

_STOP = r"(?=\.\s+[A-Z¿\"]|El nuevo texto|[:;>]|(?i:declarad)|$)"  # end of the citation
AMENDMENT_RE = re.compile(
    r"\b(?P<verb>(?i:modificad|subrogad|adicionad|derogad|sustituid|reglamentad))(?i:[oa]s?)\b"
    r"(?:\s+(?i:t[aá]citamente|parcialmente|expresamente))?\s+(?i:por)\s+(?P<cite>.{0,250}?)" + _STOP,
    re.S,
)
RULING_RE = re.compile(
    r"(?i:declarad[oa]s?)\s+(?:(?i:condicionalmente)\s+)?(?P<verdict>(?i:inexequibles?|exequibles?))\b"
    r"(?P<cite>.{0,200}?)" + _STOP,
    re.S,
)
FUENTE_RE = re.compile(r"<Fuente original compilada:\s*(?P<cite>[^>]+)>")
VER_BEFORE_RE = re.compile(r"\bver\s+(?:el|los|la|las)?\s*$", re.I)
POSSESSIVE_BEFORE_RE = re.compile(r"\bsus?\s+$", re.I)  # "el Decreto 917 de 1999, que en su artículo 1 ..."
QUOTED_HEADER_RE = re.compile(r"(?:^|\n)\"?ART[IÍ]CULOS?$")  # "ARTICULO 11." heading a quoted earlier wording


def node_id(chunk_id: str) -> str:
    """'cst-art-64-p1' -> 'cst-art-64': every part of an article is the same node."""
    return re.sub(r"-p\d+$", "", chunk_id)


def target_node(law: str | None, article: str | None, known_nodes: set[str] | None) -> str | None:
    if not law or not article or law not in PREFIX_BY_LAW:
        return None
    candidate = f"{PREFIX_BY_LAW[law]}-art-{slugify(article)}"
    return candidate if known_nodes is None or candidate in known_nodes else None


def extract_references(chunk: ArticleData, known_nodes: set[str] | None = None) -> list[ReferenceEdge]:
    """All the references in one chunk, from its current text and from its historical text."""
    edges = _extract(chunk, chunk.text, False, known_nodes)
    if chunk.historical_text:
        edges += _extract(chunk, chunk.historical_text, True, known_nodes)
    return edges


def _extract(chunk: ArticleData, text: str, in_history: bool, known_nodes: set[str] | None) -> list[ReferenceEdge]:
    source = node_id(chunk.id)
    is_code = chunk.doc_type in ("codigo", "estatuto")
    edges: list[ReferenceEdge] = []
    consumed: list[tuple[int, int]] = []  # spans already read as amendments, rulings or sources

    def add(relation: str, law: str | None, article: str | None, evidence: str) -> None:
        if law is None and article is None:
            return
        if law == chunk.law and article is not None and article == chunk.article:
            return  # an article citing itself
        edges.append(ReferenceEdge(
            source_id=source,
            source_law=chunk.law,
            source_article=chunk.article,
            relation=relation,
            target_law=law,
            target_article=article,
            target_id=target_node(law, article, known_nodes),
            evidence=re.sub(r"\s+", " ", evidence).strip()[:300],
            in_history=in_history,
        ))

    def add_citation(relation: str, cite: str, evidence: str) -> None:
        """A citation such as 'el art. 28, Ley 789 de 2002' or 'los artículos 30 y 31 de la Ley 789 de 2002'."""
        lists = list(ARTICLES_RE.finditer(cite))
        if not lists:
            for law in dict.fromkeys(find_laws(cite, chunk.law)):
                add(relation, law, None, evidence)
            return
        laws = find_laws_with_pos(cite, chunk.law)
        for m in lists:
            # "art. 28, Ley 789 de 2002" (law right after) > "D. 2053/74 Art. 1o." (law before) > law later on
            hit = match_law_at(cite, m.end(), chunk.law)
            before = [law for start, _, law in laws if start < m.start()]
            after = [law for start, _, law in laws if start >= m.end()]
            if hit:
                law = hit[0]
            elif before:
                law = before[-1]
            elif after:
                law = after[0]
            else:
                law = chunk.law if is_code else None
            for number in article_numbers(m["list"]):
                add(relation, law, number, evidence)

    for m in AMENDMENT_RE.finditer(text):
        cite = trim_citation(m["cite"], chunk.law)
        end = m.start("cite") + len(cite)
        add_citation(AMENDMENT_RELATIONS[m["verb"].lower()], cite, text[m.start(): end])
        consumed.append((m.start(), end))

    for m in RULING_RE.finditer(text):
        relation = "inexequible_por" if m["verdict"].lower().startswith("in") else "exequible_por"
        for law in dict.fromkeys(find_laws(m["cite"], chunk.law)):
            if law.startswith("Sentencia"):
                add(relation, law, None, m[0])
        consumed.append(m.span())

    for m in FUENTE_RE.finditer(text):
        add_citation("fuente", m["cite"], m[0])
        consumed.append(m.span())

    for m in ARTICLES_RE.finditer(text):
        if any(start <= m.start() < end for start, end in consumed):
            continue
        if m["word"].isupper() and QUOTED_HEADER_RE.search(text[: m.end("word")]):
            continue  # "ARTICULO 11." opening a quoted earlier wording, not a reference
        hit = match_law_at(text, m.end(), chunk.law)
        if hit:
            law, end = hit
        elif POSSESSIVE_BEFORE_RE.search(text[max(0, m.start() - 6): m.start()]):
            earlier = find_laws(text[max(0, m.start() - 200): m.start()], chunk.law)
            if not earlier:
                continue
            law, end = earlier[-1], m.end()  # "su artículo 1": the norm named just before
        elif is_code:
            law, end = chunk.law, m.end()  # "previsto en el artículo 161": same code
        else:
            continue                       # a concept citing "artículo 5" without saying of what
        relation = "ver" if VER_BEFORE_RE.search(text[max(0, m.start() - 12): m.start()]) else "referencia"
        for number in article_numbers(m["list"]):
            add(relation, law, number, text[m.start(): end])

    return edges


def build_edges(chunks: Iterable[ArticleData]) -> list[ReferenceEdge]:
    """Edges of every chunk, without duplicates (the parts of a long article share one node)."""
    chunks = list(chunks)
    known_nodes = {node_id(c.id) for c in chunks}
    unique: dict[tuple, ReferenceEdge] = {}
    for chunk in chunks:
        for edge in extract_references(chunk, known_nodes):
            key = (edge.source_id, edge.relation, edge.target_law, edge.target_article, edge.in_history)
            unique.setdefault(key, edge)
    return list(unique.values())


def load_chunks(path: Path) -> list[ArticleData]:
    with path.open(encoding="utf-8") as fh:
        return [ArticleData.model_validate_json(line) for line in fh if line.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--chunks", type=Path, default=CHUNKS_FILE, help="output of embeddings.chunks_docs")
    parser.add_argument("--out", type=Path, default=EDGES_FILE)
    args = parser.parse_args()

    if not args.chunks.exists():
        sys.exit(f"{args.chunks} not found: run `uv run python -m embeddings.chunks_docs` first")
    edges = build_edges(load_chunks(args.chunks))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as fh:
        for edge in edges:
            fh.write(edge.model_dump_json() + "\n")

    by_relation = Counter(e.relation for e in edges)
    linked = sum(1 for e in edges if e.target_id)
    print(f"{len(edges)} edges written to {args.out} ({linked} point to an article in the corpus)")
    for relation, count in by_relation.most_common():
        print(f"  {relation}: {count}")


if __name__ == "__main__":
    main()
