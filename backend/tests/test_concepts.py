from glotty.lang.align import Op, align_by_sentence
from glotty.lang.concepts import Finding, Reading, build_concept, concepts_for, label_window, read_sentence
from glotty.lang.morph import Token, text_of, to_token
from glotty.language import FeatureSwapSpec

# Tokens shaped like the annotation rows: [text, lemma, pos, feats, sent, space].
PAST = "Mood=Ind|Number=Plur|Person=3|Tense=Past|VerbForm=Fin"
IMP = "Mood=Ind|Number=Plur|Person=3|Tense=Imp|VerbForm=Fin"


def t(text: str, lemma: str | None = None, pos: str = "NOUN", feats: str = "", sent: int = 0, space: int = 1) -> Token:
    return to_token([text, lemma if lemma is not None else text.lower(), pos, feats, sent, space])


def verb(text: str, lemma: str, feats: str, sent: int = 0) -> Token:
    return t(text, lemma, "VERB", feats, sent)


def op(learner: list[Token], corrected: list[Token]) -> Op:
    return Op("change", learner, corrected)


# Built from the Spanish language pack (data/languages/es/language.json), as the importers do.
CONCEPTS = concepts_for("es")
PRET_IMP, POR_PARA = CONCEPTS["pret_imp"], CONCEPTS["por_para"]


def test_pret_imp_swap_of_one_verb_is_an_error():
    r = PRET_IMP.read(op([verb("fueron", "ser", PAST)], [verb("eran", "ser", IMP)]))
    assert r == Reading(findings=[Finding("pret_imp", "fueron", "eran")])


def test_pret_imp_conditional_future_and_other_changes_are_never_aspect_errors():
    cnd = "Mood=Cnd|Number=Sing|Person=3|VerbForm=Fin"
    fut = "Mood=Ind|Number=Sing|Person=1|Tense=Fut|VerbForm=Fin"
    # Conditional -> preterite touches a target form: not used either way.
    assert PRET_IMP.read(op([verb("imaginaría", "imaginar", cnd)], [verb("imaginó", "imaginar", PAST)])) == Reading(
        unreadable=True
    )
    # Conditional -> future: no target form at all.
    assert PRET_IMP.read(op([verb("olvidaría", "olvidar", cnd)], [verb("olvidaré", "olvidar", fut)])) == Reading()
    # Same tense, another person (fue -> fui): the preterite is confirmed, not an aspect error.
    assert PRET_IMP.read(op([verb("fue", "ser", PAST)], [verb("fui", "ser", PAST)])) == Reading(kept=["fue"])
    # Present -> imperfect (hay -> había): a tense error, not a pret/imp choice; not used either way.
    pres = "Mood=Ind|Number=Sing|Person=3|Tense=Pres|VerbForm=Fin"
    assert PRET_IMP.read(op([verb("hay", "haber", pres)], [verb("había", "haber", IMP)])).unreadable
    # Verb changed, aspect kept (era -> estaba): confirmed. Verb and aspect changed (fue -> estaba): mixed, not used.
    assert PRET_IMP.read(op([verb("era", "ser", IMP)], [verb("estaba", "estar", IMP)])).kept == ["era"]
    assert PRET_IMP.read(op([verb("fue", "ser", PAST)], [verb("estaba", "estar", IMP)])).unreadable
    # An aspect swap inside a wider rewrite is still an error.
    inf = "VerbForm=Inf"
    rewrite = op(
        [verb("necesité", "necesitar", PAST), t("a", "a", "ADP"), verb("ser", "ser", inf)],
        [verb("necesitaba", "necesitar", IMP), verb("estar", "estar", inf)],
    )
    assert PRET_IMP.read(rewrite).findings == [Finding("pret_imp", "necesité", "necesitaba")]
    # A verb the corrector only inserted: the learner made no choice.
    assert PRET_IMP.read(op([], [verb("tomó", "tomar", PAST)])) == Reading()
    # Different verbs.
    assert PRET_IMP.read(op([verb("comió", "comer", PAST)], [verb("bebía", "beber", IMP)])).findings == []


def test_por_para_only_a_one_word_swap_is_an_error():
    assert POR_PARA.read(op([t("para", "para", "ADP")], [t("por", "por", "ADP")])) == Reading(
        findings=[Finding("por_para", "para", "por")]
    )
    assert POR_PARA.read(op([t("para", "para", "ADP")], [])) == Reading(unreadable=True)
    assert POR_PARA.read(op([t("para", "para", "ADP")], [t("de", "de", "ADP")])) == Reading(unreadable=True)
    # A por/para the corrector only inserted is ignored.
    assert POR_PARA.read(op([], [t("para", "para", "ADP")])) == Reading()
    # The verb parar ("el autobús para aquí") is not a target form.
    assert not POR_PARA.is_target(t("para", "parar", "VERB", "Mood=Ind|Tense=Pres|VerbForm=Fin"))


def test_align_by_sentence_keeps_each_change_on_its_sentence_and_label_window_reads_it():
    learner = [
        t("Fui", "ir", "VERB", PAST, 0), t("al", "al", "ADP", "", 0), t("parque", "parque", "NOUN", "", 0),
        t("ayer", "ayer", "ADV", "", 0, 0), t(".", ".", "PUNCT", "", 0),
        t("Hablamos", "hablar", "VERB", PAST, 1), t("para", "para", "ADP", "", 1), t("dos", "dos", "NUM", "", 1),
        t("horas", "hora", "NOUN", "", 1, 0), t(".", ".", "PUNCT", "", 1, 0),
    ]  # fmt: skip
    corrected = [t("por", "por", "ADP", "", 1) if x.text == "para" else x for x in learner]
    first, second = align_by_sentence(learner, corrected)
    assert read_sentence(POR_PARA, first).findings == []
    assert read_sentence(POR_PARA, second).findings == [Finding("por_para", "para", "por")]
    # The whole response is labelled: an error in either sentence makes it an error.
    assert label_window(POR_PARA, first, second).kind == "error"
    assert label_window(POR_PARA, second, first).kind == "error"
    # pret_imp: the preterites were left as written -> correct.
    label = label_window(PRET_IMP, first, second)
    assert (label.kind, label.findings, label.untouched) == ("correct", [], ["Fui", "Hablamos"])
    assert text_of(learner) == "Fui al parque ayer. Hablamos para dos horas."


def test_a_new_concept_is_a_spec_not_code():
    mood = build_concept(
        FeatureSwapSpec(
            key="ind_sub",
            cluster="es.gram.mood.ind_sub",
            name="Indicative vs subjunctive",
            code_prefix="MOD",
            detector="feature-swap",
            pos=["VERB", "AUX"],
            require={"VerbForm": "Fin"},
            feature="Mood",
            values=("Ind", "Sub"),
        )
    )
    ind = "Mood=Ind|Number=Sing|Person=3|Tense=Pres|VerbForm=Fin"
    sub = "Mood=Sub|Number=Sing|Person=3|Tense=Pres|VerbForm=Fin"
    assert mood.read(op([verb("viene", "venir", ind)], [verb("venga", "venir", sub)])).findings == [
        Finding("ind_sub", "viene", "venga")
    ]
    assert mood.is_target(verb("venía", "venir", IMP)), "imperfect indicative is a mood target too"
