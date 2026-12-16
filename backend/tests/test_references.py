import pytest

from graph.references import (
    article_numbers,
    build_edges,
    extract_references,
    normalize_law,
)
from models.models import ArticleData

CST = "Decreto Ley 2663 de 1950 (Código Sustantivo del Trabajo)"
ET = "Decreto 624 de 1989 (Estatuto Tributario)"


def chunk(text: str, *, id: str = "cst-art-10-p0", article: str | None = "10", law: str = CST,
          doc_type: str = "codigo", historical_text: str | None = None) -> ArticleData:
    return ArticleData(id=id, doc_type=doc_type, law=law, article=article, text=text,
                       historical_text=historical_text, source="test.pdf")


def targets(edges, relation=None):
    return [(e.relation, e.target_law, e.target_article) for e in edges if relation in (None, e.relation)]


# --------------------------------------------------------------------------- helpers

@pytest.mark.parametrize(
    "kind, num, year, expected",
    [
        ("Ley", "50", "1990", "Ley 50 de 1990"),
        ("Decreto Nacional", "089", "2014", "Decreto 89 de 2014"),
        ("Decreto Legislativo", "204", "1957", "Decreto 204 de 1957"),
        ("D", "2053", "74", "Decreto 2053 de 1974"),
        ("Sentencia", "C- 019", "2004", "Sentencia C-019 de 2004"),
        ("Decreto Ley", "2663", "1950", CST),  # a law of our corpus gets the name its chunks use
        ("Decreto", "624", "1989", ET),
    ],
)
def test_normalize_law(kind, num, year, expected):
    assert normalize_law(kind, num, year) == expected


def test_article_numbers():
    assert article_numbers("30, 31, 32, 33, 34, 35, 36,37, 38 ,39, 40 y 41") == [str(n) for n in range(30, 42)]
    assert article_numbers("1o.") == ["1"]
    assert article_numbers("356-2") == ["356-2"]
    assert article_numbers("97-A") == ["97-A"]


# --------------------------------------------------------------------------- amendments

def test_modified_by_article_of_a_law():
    edges = extract_references(chunk("IGUALDAD. Modificado por el art. 2, Ley 1496 de 2011. Todos los trabajadores..."))
    assert targets(edges) == [("modificado_por", "Ley 1496 de 2011", "2")]
    assert edges[0].source_id == "cst-art-10"
    assert edges[0].evidence == "Modificado por el art. 2, Ley 1496 de 2011"


def test_estatuto_tributario_editor_note():
    text = "<Artículo modificado por el artículo 2 de la Ley 1607 de 2012. El nuevo texto es el siguiente:> Para..."
    edges = extract_references(chunk(text, id="et-art-10-p0", law=ET, doc_type="estatuto"))
    assert targets(edges) == [("modificado_por", "Ley 1607 de 2012", "2")]


def test_repealed_by_several_articles():
    text = "Derogado tácitamente por los Artículos 30, 31, 32 y 41 de la Ley 789 de 2002."
    edges = extract_references(chunk(text))
    assert targets(edges) == [("derogado_por", "Ley 789 de 2002", n) for n in ("30", "31", "32", "41")]


def test_amendment_by_a_whole_law_or_decree():
    edges = extract_references(chunk("Subrogado por La ley 100 de 1993. Reglamentado por el Decreto Nacional 089 de 2014."))
    assert targets(edges) == [("subrogado_por", "Ley 100 de 1993", None), ("reglamentado_por", "Decreto 89 de 2014", None)]


def test_an_amendment_is_not_also_a_plain_reference():
    edges = extract_references(chunk("Adicionado por el art. 51, Ley 50 de 1990. El nuevo texto es el siguiente: ..."))
    assert [e.relation for e in edges] == ["adicionado_por"]


# --------------------------------------------------------------------------- rulings and sources

def test_constitutional_court_rulings():
    text = ("NOTA: El texto subrayado fue declarado INEXEQUIBLE por la Corte Constitucional mediante Sentencia "
            "C- 019 de2004; el texto en cursiva fue declarado EXEQUIBLE mediante Sentencia C-330 de 2012.")
    assert targets(extract_references(chunk(text))) == [
        ("inexequible_por", "Sentencia C-019 de 2004", None),
        ("exequible_por", "Sentencia C-330 de 2012", None),
    ]


def test_ruling_without_a_sentence_number_gives_no_edge():
    text = "declarado INEXEQUIBLE por la Corte Suprema de Justicia mediante providencia del 18 de julio de 1973."
    assert extract_references(chunk(text)) == []


def test_compiled_source_of_the_estatuto():
    text = "<Fuente original compilada: D. 2053/74 Art. 3o. Inc. 3o.> Los bienes destinados a fines especiales..."
    edges = extract_references(chunk(text, id="et-art-11-p0", article="11", law=ET, doc_type="estatuto"))
    assert targets(edges) == [("fuente", "Decreto 2053 de 1974", "3")]


# --------------------------------------------------------------------------- plain references

def test_reference_inside_a_code_points_to_the_same_code():
    edges = extract_references(chunk("El límite previsto en el artículo 161 puede ser elevado."),
                               known_nodes={"cst-art-161"})
    assert targets(edges) == [("referencia", CST, "161")]
    assert edges[0].target_id == "cst-art-161"


def test_target_id_only_for_articles_in_the_corpus():
    edges = extract_references(chunk("según el artículo 900."), known_nodes={"cst-art-161"})
    assert edges[0].target_id is None


def test_reference_from_a_concept_to_the_estatuto():
    text = "La sanción prevista en el artículo 644 del Estatuto Tributario y el inciso 3° del artículo 206 del E. T."
    edges = extract_references(chunk(text, id="dian-concepto-214-p0", article=None,
                                     law="Concepto tributario DIAN 1 de 2002", doc_type="concepto"),
                               known_nodes={"et-art-644"})
    assert targets(edges) == [("referencia", ET, "644"), ("referencia", ET, "206")]
    assert [e.target_id for e in edges] == ["et-art-644", None]


def test_concept_citing_an_article_without_its_law_gives_no_edge():
    edges = extract_references(chunk("de acuerdo con el artículo 5.", id="dian-concepto-1-p0", article=None,
                                     law="Concepto tributario DIAN 1 de 2002", doc_type="concepto"))
    assert edges == []


def test_see_reference():
    edges = extract_references(chunk("Ver el art. 1, Ley 13 de 1972."))
    assert targets(edges) == [("ver", "Ley 13 de 1972", "1")]


def test_other_codes_and_self_references():
    edges = extract_references(chunk("de conformidad con los artículos 411 y concordantes del Código Civil; "
                                     "ver el artículo 10 de este Código", article="10"))
    assert targets(edges) == [("referencia", "Código Civil", "411")]  # article 10 citing itself is dropped


def test_possessive_points_to_the_norm_named_before():
    text = ("el Manual fue derogado por el Decreto 917 de 1999, que en su artículo 1 prevé que se aplica de "
            "conformidad con los artículos 38, siguientes y concordantes de la Ley 100 de 1993")
    edges = extract_references(chunk(text, id="cst-art-209-p0", article="209"))
    assert targets(edges) == [
        ("derogado_por", "Decreto 917 de 1999", None),
        ("referencia", "Decreto 917 de 1999", "1"),
        ("referencia", "Ley 100 de 1993", "38"),
    ]


# --------------------------------------------------------------------------- history and the whole corpus

def test_historical_text_edges_are_flagged_and_quoted_headers_skipped():
    history = ("Texto original del Decreto 2351 de 1965:\nARTICULO 11. CLASIFICACION. Los salarios del "
               "artículo 2495 del Código Civil.")
    edges = extract_references(chunk("Texto vigente.", historical_text=history))
    assert targets(edges) == [("referencia", "Código Civil", "2495")]
    assert edges[0].in_history is True


def test_build_edges_merges_the_parts_of_an_article():
    parts = [
        chunk("Modificado por el art. 28, Ley 789 de 2002. ...", id="cst-art-64-p0", article="64"),
        chunk("... modificado por el art. 28, Ley 789 de 2002 ... artículo 65", id="cst-art-64-p1", article="64"),
        chunk("Texto.", id="cst-art-65-p0", article="65"),
    ]
    edges = build_edges(parts)
    assert sorted(targets(edges)) == [("modificado_por", "Ley 789 de 2002", "28"), ("referencia", CST, "65")]
    assert next(e for e in edges if e.relation == "referencia").target_id == "cst-art-65"
