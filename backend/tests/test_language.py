import pytest

from glotty.lang.morph import by_sentence, fold, parse_feats, text_of, to_token
from glotty.language import concept_taxonomy, load_language
from glotty.taxonomy import render_codes


def test_spanish_pack_loads_with_both_concepts():
    pack = load_language("es")
    assert (pack.code, pack.spacy_model, pack.taxonomy) == ("es", "es_core_news_lg", "v2")
    assert [c.key for c in pack.concepts] == ["pret_imp", "por_para"]
    assert pack.concept("pret_imp").detector == "feature-swap"
    assert pack.concept("por_para").words == ["por", "para"]
    with pytest.raises(KeyError):
        pack.concept("nope")
    with pytest.raises(FileNotFoundError):
        load_language("xx")


def test_concept_taxonomy_and_render_codes():
    pack = load_language("es")
    codes = concept_taxonomy(pack, "pret_imp")
    assert [c.code for c in codes][:2] == ["ASP.01", "ASP.02"]
    text = render_codes(codes[:1])
    assert text.startswith(f"### ASP.01: {codes[0].name} ({codes[0].domain})\n{codes[0].definition}")


def test_morph_helpers():
    assert parse_feats("Mood=Ind|Tense=Past") == {"Mood": "Ind", "Tense": "Past"}
    assert parse_feats("") == {}
    assert fold("Él PIDIÓ") == "el pidio"
    tokens = [to_token(["Hola", "hola", "INTJ", "", 0, 0]), to_token([".", ".", "PUNCT", "", 0, 1]),
              to_token(["Adiós", "adiós", "INTJ", "", 2, 0])]  # fmt: skip
    assert [[t.text for t in s] for s in by_sentence(tokens)] == [["Hola", "."], ["Adiós"]]
    assert text_of(tokens) == "Hola. Adiós"


def test_annotate_with_spacy_when_available():
    spacy = pytest.importorskip("spacy")
    from glotty.lang.morph import annotate

    try:
        spacy.load("es_core_news_sm")
        model = "es_core_news_sm"
    except OSError:
        try:
            spacy.load("es_core_news_lg")
            model = "es_core_news_lg"
        except OSError:
            pytest.skip("no Spanish spaCy model installed")
    [tokens] = annotate(["Ayer fuimos al parque. Hacía sol."], model)
    assert text_of(tokens) == "Ayer fuimos al parque. Hacía sol."
    fuimos = next(t for t in tokens if t.text == "fuimos")
    assert fuimos.feats.get("Tense") == "Past"
    assert {t.sent for t in tokens} == {0, 1}
