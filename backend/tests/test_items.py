"""Practice items: the synchronous check, generation's validation, the detector measurement, the endpoints."""

import re

import pytest
from fastapi.testclient import TestClient
from test_detect import FakeScorer

from glotty.items import Distractor, Item, blank_offset, token_at
from glotty.items.check import check
from glotty.items.generate import Draft, ItemCheck, Rejection, judge_agrees, validate
from glotty.lang.morph import Token, parse_feats
from glotty.language import load_language

IMP1 = "Mood=Ind|Number=Sing|Person=1|Tense=Imp|VerbForm=Fin"
IMP3 = "Mood=Ind|Number=Sing|Person=3|Tense=Imp|VerbForm=Fin"
PAST1 = "Mood=Ind|Number=Sing|Person=1|Tense=Past|VerbForm=Fin"
PAST3 = "Mood=Ind|Number=Sing|Person=3|Tense=Past|VerbForm=Fin"

# word -> (lemma, pos, feats): enough Spanish for the passages below.
LEXICON = {
    "llegaba": ("llegar", "VERB", IMP1),
    "llegué": ("llegar", "VERB", PAST1),
    "llegó": ("llegar", "VERB", PAST3),
    "llegaban": ("llegar", "VERB", "Mood=Ind|Number=Plur|Person=3|Tense=Imp|VerbForm=Fin"),
    "llovía": ("llover", "VERB", IMP3),
    "sonó": ("sonar", "VERB", PAST3),
    "era": ("ser", "AUX", IMP3),
    "fue": ("ser", "AUX", PAST3),
    "por": ("por", "ADP", ""),
    "para": ("para", "ADP", ""),
}


def analyze_one(text: str) -> list[Token]:
    """A stand-in for spaCy: words and punctuation, features from LEXICON."""
    out = []
    for m in re.finditer(r"\w+|[^\w\s]", text):
        lemma, pos, feats = LEXICON.get(m.group().lower(), (m.group().lower(), "NOUN", ""))
        if not m.group().isalnum():
            pos = "PUNCT"
        space = m.end() < len(text) and text[m.end()] == " "
        out.append(Token(m.group(), lemma, pos, parse_feats(feats), 0, space))
    return out


def analyze(texts: list[str]) -> list[list[Token]]:
    return [analyze_one(t) for t in texts]


def aspect_item(id: str = "es-pret_imp-test") -> Item:
    return Item(
        id=id,
        language="es",
        concept="pret_imp",
        formats=["choice", "cloze"],
        code="ASP.02",
        context="Llovía mucho.",
        sentence="Yo ___ a casa cuando sonó el teléfono.",
        lemma="llegar",
        answers=["llegaba"],
        distractors=[Distractor(form="llegué", code="ASP.02")],
        values={"llegaba": "Imp", "llegué": "Past"},
        generator_version="test",
    )


def por_para_item() -> Item:
    return Item(
        id="es-por_para-test",
        language="es",
        concept="por_para",
        formats=["choice"],
        code="PRP.03",
        context="",
        sentence="Viví en Madrid ___ dos años.",
        answers=["por"],
        distractors=[Distractor(form="para", code="PRP.03")],
        generator_version="test",
    )


# --- the synchronous check ---------------------------------------------------


def test_the_key_is_correct_and_a_distractor_incorrect_with_its_code():
    item = aspect_item()
    assert check(item, "llegaba").evaluation == "correct"
    wrong = check(item, "llegué")
    assert (wrong.evaluation, wrong.diagnosis_code, wrong.version) == ("incorrect", "ASP.02", "key/v1")


def test_case_spacing_and_punctuation_around_the_answer_are_ignored():
    assert check(aspect_item(), "  Llegaba. ").evaluation == "correct"
    assert check(por_para_item(), "¡POR!").evaluation == "correct"


def test_a_missing_accent_is_forgiven_with_a_note():
    result = check(aspect_item(), "llegue")
    assert (result.evaluation, result.diagnosis_code) == ("incorrect", "ASP.02")
    assert "llegué" in result.note


def test_an_unknown_answer_is_unscored_never_wrong():
    assert check(aspect_item(), "llegabaa").evaluation == "unscored"
    assert check(aspect_item(), "").evaluation == "unscored"
    assert check(aspect_item(), "yo llegaba").evaluation == "unscored"


def test_a_cloze_reads_the_aspect_of_another_person():
    item = aspect_item()
    right = check(item, "llegaban", analyze_one)
    assert right.evaluation == "correct" and "llegaba" in right.note
    wrong = check(item, "llegó", analyze_one)
    assert (wrong.evaluation, wrong.diagnosis_code) == ("incorrect", "ASP.02")
    # Another verb is not the item's verb: unscored.
    assert check(item, "llovía", analyze_one).evaluation == "unscored"


def test_the_blank_is_found_in_the_passage():
    item = aspect_item()
    text = item.text("llegaba")
    assert text == "Llovía mucho. Yo llegaba a casa cuando sonó el teléfono."
    tokens = analyze_one(text)
    assert tokens[token_at(tokens, text, blank_offset(item))].text == "llegaba"


def test_options_do_not_give_away_the_answer():
    assert aspect_item().options == ["llegaba", "llegué"]
    assert por_para_item().options == ["para", "por"]


# --- validation at generation time ----------------------------------------------


def draft(**kw) -> Draft:
    base = {
        "context": "Llovía mucho.",
        "sentence": "Yo ___ a casa cuando sonó el teléfono.",
        "answer": "llegaba",
        "lemma": "llegar",
        "distractor_code": "ASP.02",
        "rationale": "An arrival in progress, interrupted.",
    }
    return Draft(**{**base, **kw})


def test_a_valid_draft_gets_its_distractor_from_the_conjugator():
    key = validate(draft(), load_language("es"), "pret_imp", analyze)
    assert not isinstance(key, Rejection)
    assert key["answers"] == ["llegaba"]
    assert [d.form for d in key["distractors"]] == ["llegué"]
    assert key["values"] == {"llegaba": "Imp", "llegué": "Past"}
    assert key["morphology"]["round_trip"] is True


@pytest.mark.parametrize(
    ("change", "stage", "reason"),
    [
        ({"sentence": "Yo llegaba a casa."}, "structure", "exactly one blank"),
        ({"answer": "se quedaba"}, "structure", "not one word"),
        ({"distractor_code": "PRP.01"}, "structure", "not a code of pret_imp"),
        ({"lemma": "ir"}, "morphology", "not ir"),
        ({"answer": "casa"}, "morphology", "not a target form"),
        ({"context": "Yo llegaba tarde."}, "structure", "gives the answer away"),
    ],
)
def test_a_draft_that_fails_a_check_is_rejected_with_the_reason(change, stage, reason):
    result = validate(draft(**change), load_language("es"), "pret_imp", analyze)
    assert isinstance(result, Rejection)
    assert result.stage == stage and reason in result.reason


def test_por_para_drafts_swap_the_word():
    d = draft(context="", sentence="Viví en Madrid ___ dos años.", answer="por", lemma="", distractor_code="PRP.03")
    key = validate(d, load_language("es"), "por_para", analyze)
    assert [x.form for x in key["distractors"]] == ["para"] and key["values"] == {}


def test_the_judge_must_pick_the_key_find_it_natural_and_name_the_code():
    ok = ItemCheck(answer="llegaba", diagnosis_code="ASP.02", natural=True, reason="")
    assert judge_agrees(ok, "llegaba", "ASP.02") is None
    assert "BOTH" in judge_agrees(ok.model_copy(update={"answer": "BOTH"}), "llegaba", "ASP.02")
    assert "unnatural" in judge_agrees(ok.model_copy(update={"natural": False}), "llegaba", "ASP.02")
    assert "ASP.01" in judge_agrees(ok.model_copy(update={"diagnosis_code": "ASP.01"}), "llegaba", "ASP.02")


# --- the detector on items -----------------------------------------------------


def test_measure_scores_the_answer_against_the_distractor(tmp_path, monkeypatch):
    from glotty.detect import Detector
    from glotty.detect.rule import BETO, QWEN
    from glotty.items import measure as m

    items = [aspect_item(), aspect_item(id="es-pret_imp-other")]
    monkeypatch.setattr(m, "read_item_file", lambda lang, concept: items)
    monkeypatch.setattr(m, "scores_file", lambda lang, concept: tmp_path / "scores.jsonl")
    right, wrong = items[0].text("llegaba"), items[0].text("llegué")
    # Both models prefer the answer by 5 nats: the distractor is caught; the answer is not flagged.
    scorers = {QWEN: FakeScorer({right: -40.0, wrong: -45.0}), BETO: FakeScorer({right: -50.0, wrong: -55.0})}
    monkeypatch.setattr(Detector, "scorer", lambda self, ref: scorers[ref])
    scored = m.measure("es", "pret_imp")
    assert [(s.caught, s.false_accusation) for s in scored] == [(True, False), (True, False)]
    assert "2/2 (100%)" in m.report("pret_imp", scored)
    # Cached: a second run scores nothing.
    monkeypatch.setattr(Detector, "scorer", lambda self, ref: pytest.fail("scored again"))
    assert len(m.measure("es", "pret_imp")) == 2


# --- the endpoints ---------------------------------------------------------------


@pytest.fixture
def client(db, monkeypatch):
    from glotty import db as database
    from glotty.api.app import app
    from glotty.api.items import get_analyzer
    from glotty.auth import email as mail
    from glotty.config import settings
    from glotty.models import Item as ItemRow

    monkeypatch.setenv("GLOTTY_JWT_SECRET", "test-secret-" + "x" * 40)
    monkeypatch.setenv("GLOTTY_EMAIL_BACKEND", "console")
    monkeypatch.setattr(mail, "send", lambda m: None)
    settings.cache_clear()
    i = aspect_item()
    db.add(
        ItemRow(
            id=i.id, language="es", concept="pret_imp", concept_id="es.gram.aspect.pret_imp", level="B1",
            formats=i.formats, code=i.code,
            content={"context": i.context, "sentence": i.sentence, "lemma": i.lemma},
            answer_key={"answers": i.answers, "distractors": [d.model_dump() for d in i.distractors], "values": i.values},
            generator_version="test", validation={},
        )
    )  # fmt: skip
    db.flush()
    app.dependency_overrides[database.get_session] = lambda: db
    app.dependency_overrides[get_analyzer] = lambda: lambda language, text: analyze_one(text)
    yield TestClient(app, base_url="https://testserver")
    app.dependency_overrides.clear()
    settings.cache_clear()


def signed_in(client) -> dict:
    token = client.post(
        "/v1/auth/register", json={"email": "ana@example.com", "password": "correct horse battery"}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.db
def test_items_are_listed_without_their_key(client):
    assert client.get("/v1/items", params={"concept": "pret_imp"}).status_code == 401
    [item] = client.get("/v1/items", params={"concept": "pret_imp"}, headers=signed_in(client)).json()
    assert item["sentence"] == "Yo ___ a casa cuando sonó el teléfono."
    assert item["options"] == ["llegaba", "llegué"]
    assert not {"answers", "distractors", "values", "code"} & set(item)


@pytest.mark.db
def test_an_answer_gets_a_sync_verdict_and_the_key(client):
    auth = signed_in(client)
    url = "/v1/items/es-pret_imp-test/answer"
    r = client.post(url, json={"format": "choice", "response": "llegué"}, headers=auth).json()
    assert (r["evaluation"], r["diagnosis_code"], r["eval_path"], r["answers"]) == (
        "incorrect", "ASP.02", "sync", ["llegaba"],
    )  # fmt: skip
    r = client.post(url, json={"format": "cloze", "response": "llegaban"}, headers=auth).json()
    assert r["evaluation"] == "correct"
    assert (
        client.post("/v1/items/nope/answer", json={"format": "choice", "response": "x"}, headers=auth).status_code
        == 404
    )
