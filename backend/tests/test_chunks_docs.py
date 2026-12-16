from datetime import date

import pytest

from embeddings import chunks_docs
from embeddings.chunks_docs import (
    DOCS_DIR,
    SOURCES,
    article_key,
    parse_concept_index,
    parse_document,
    parse_spanish_date,
    reflow,
    split_articles,
    split_by_size,
)


def lines(*texts: str, page: int = 1) -> list[tuple[int, str]]:
    return [(page, t) for t in texts]


# --------------------------------------------------------------------------- helpers

@pytest.mark.parametrize(
    "text, expected",
    [
        ("Concepto tributario 040403 del 28 de abril de 2000", date(2000, 4, 28)),
        ("Concepto tributario 015071 de marzo 25 de 2003", date(2003, 3, 25)),
        ("Concepto tributario 016818 de abril 1° de 2003", date(2003, 4, 1)),
        ("Concepto tributario 094756 del 28 de septiembre 2000", date(2000, 9, 28)),
        ("Oficio 038866 de 1° julio de 2014", date(2014, 7, 1)),
        ("Oficio tributario 1145 del 2 febrero de 2016", date(2016, 2, 2)),
        ("Concepto tributario 025039 de 2002 (sin fecha)", None),
        ("Oficio 077298 de diciembre de 2 2013", None),
    ],
)
def test_parse_spanish_date(text, expected):
    assert parse_spanish_date(text) == expected


def test_reflow_joins_visual_lines_and_keeps_paragraphs():
    text = reflow(["El trabajo goza de la protección", "del Estado.", "Los funcionarios presta-", "rán protección."])
    assert text == "El trabajo goza de la protección del Estado.\nLos funcionarios prestarán protección."


def test_split_by_size_respects_the_limit_and_keeps_the_text():
    paragraphs = [f"Párrafo {i}. " + "texto " * 40 for i in range(10)]
    text = "\n".join(paragraphs)
    parts = split_by_size(text, 600)
    assert len(parts) > 1
    assert all(len(p) <= 600 for p in parts)
    assert "\n".join(parts).split() == text.split()


def test_split_by_size_cuts_a_paragraph_without_sentence_breaks():
    parts = split_by_size("x" * 2500, 1000)
    assert [len(p) for p in parts] == [1000, 1000, 500]


def test_article_key_orders_suffixes():
    numbers = ["13", "12-2", "12", "97-A", "12-1", "97"]
    assert sorted(numbers, key=article_key) == ["12", "12-1", "12-2", "13", "97", "97-A"]


# --------------------------------------------------------------------------- article splitting

def test_split_articles_reads_number_title_and_section():
    articles, rejected = split_articles(lines(
        "TITULO I.",
        "CONTRATO INDIVIDUAL DE TRABAJO.",
        "CAPITULO I.",
        "DEFINICION Y NORMAS GENERALES.",
        "ARTICULO 22. DEFINICION.",
        "1. Contrato de trabajo es aquel por el cual una persona natural se obliga.",
        "ARTICULO 23. ELEMENTOS ESENCIALES. Subrogado por el art. 1, Ley 50 de 1990.",
    ))
    assert [a.number for a in articles] == ["22", "23"]
    assert articles[0].section == "TITULO I. CONTRATO INDIVIDUAL DE TRABAJO > CAPITULO I. DEFINICION Y NORMAS GENERALES"
    assert articles[0].lines == ["DEFINICION.", "1. Contrato de trabajo es aquel por el cual una persona natural se obliga."]
    assert rejected == []


def test_split_articles_rejects_quoted_earlier_wording():
    articles, rejected = split_articles(lines(
        "ARTICULO 23. ELEMENTOS ESENCIALES. Subrogado por el art. 1, Ley 50 de 1990.",
        "Texto nuevo.",
        "Texto anterior:",
        "ARTICULO 23. ELEMENTOS ESENCIALES.",       # the old wording of the same article
        "Texto viejo.",
        "Texto original del Decreto 2351 de 1965:",
        "ARTICULO 11. CLASIFICACION.",             # an article of another decree
        "ARTICULO 24. PRESUNCION. Se presume.",
    ))
    assert [a.number for a in articles] == ["23", "24"]
    assert len(rejected) == 2
    assert "Texto anterior:" in articles[0].lines


def test_split_articles_joins_a_header_split_over_two_lines():
    articles, _ = split_articles(lines("ARTICULO 155. EMBARGO.", "Texto.", "ARTICULO", "156.", "EXCEPCION", "A FAVOR."))
    assert [a.number for a in articles] == ["155", "156"]


def test_split_articles_accepts_unnumbered_added_articles():
    articles, _ = split_articles(lines(
        "ARTICULO 163. EXCEPCIONES.",
        "Texto anterior:",
        "Texto viejo.",
        "ARTICULO. DEDICACIÓN EXCLUSIVA. Artículo",
        "adicionado por el artículo 21 de la Ley 50 de 1990.",
    ))
    assert [a.number for a in articles] == ["163", "s/n"]


def test_split_articles_ignores_numbers_that_jump_too_far():
    articles, rejected = split_articles(lines("ARTICULO 10. A.", "ARTICULO 450. B.", "ARTICULO 11. C."))
    assert [a.number for a in articles] == ["10", "11"]
    assert rejected == ["p1: ARTICULO 450. B."]


def test_parse_concept_index(monkeypatch):
    fake_lines = lines(
        "1. Responsabilidad solidaria de los consorciados. Los consorciados responden",
        "solidariamente.",
        "Concepto tributario 040403 del 28 de abril de 2000",
        "3.Dos por mil",                            # entry 2 is missing and there is no space after the dot
        "Oficio 9354 de 2017 (D.O. 50.287)",
    )
    monkeypatch.setattr(chunks_docs, "extract_lines", lambda path, source: fake_lines)
    chunks, stats = parse_concept_index(DOCS_DIR / "Conceptos-DIAN.pdf", SOURCES["Conceptos-DIAN.pdf"], 4000)

    assert [c.id for c in chunks] == ["dian-concepto-1-p0", "dian-concepto-3-p0"]
    assert chunks[0].law == "Concepto tributario DIAN 040403 de 2000"
    assert chunks[0].date == date(2000, 4, 28)
    assert chunks[0].title == "Responsabilidad solidaria de los consorciados"
    assert chunks[1].law == "Oficio DIAN 9354 de 2017"
    assert chunks[1].date is None
    assert stats["without_reference"] == []


# --------------------------------------------------------------------------- real corpus

def corpus_file(name: str):
    path = DOCS_DIR / name
    if not path.exists():
        pytest.skip(f"{name} is not in docs/")
    return path


@pytest.mark.corpus
def test_codigo_sustantivo_del_trabajo_has_every_article():
    doc, stats = parse_document(corpus_file("CODIGO-SUSTANTIVO-DEL-TRABAJO-DECRETO-LEY-2663-DE-1950-16_10_2014.pdf"))
    numbers = {a.article for a in doc.articles}
    assert stats["missing_numbers"] == []
    assert {str(n) for n in range(1, 493)} <= numbers
    assert {"97-A", "416-A", "s/n"} <= numbers

    art64 = next(a for a in doc.articles if a.id == "cst-art-64-p0")
    assert art64.title == "TERMINACION UNILATERAL DEL CONTRATO DE TRABAJO SIN JUSTA CAUSA"
    assert art64.section.endswith("CAPITULO VI. TERMINACION DEL CONTRATO DE TRABAJO")
    assert art64.date == date(1950, 8, 5)
    assert art64.historical_text.startswith("Texto modificado por la Ley 50 de 1990")


@pytest.mark.corpus
def test_estatuto_tributario_articles():
    doc, stats = parse_document(corpus_file(
        "Leyes desde 1992 - Vigencia expresa y control de constitucionalidad [ESTATUTO_TRIBUTARIO].pdf"))
    numbers = [a.article for a in doc.articles if a.chunk_index == 0]
    assert numbers[:3] == ["1", "2", "3"]
    assert numbers[-1] == "21"
    assert {"12-1", "19-5", "20-3"} <= set(numbers)
    assert stats["rejected_headers"] == []


@pytest.mark.corpus
def test_dian_concept_index_has_every_entry():
    doc, stats = parse_document(corpus_file("Conceptos-DIAN.pdf"))
    assert stats["articles"] == 964  # 1..965 without 919, which the source skips
    assert all(c.law for c in doc.articles)
