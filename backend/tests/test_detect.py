from glotty.detect import Detector
from glotty.detect.pairs import pairs_for
from glotty.detect.rule import BETO, QWEN, RULE_VERSION, RULES, flagged
from glotty.lang.concepts import concepts_for
from glotty.lang.morph import to_token
from glotty.language import load_language

PAST3 = "Mood=Ind|Number=Sing|Person=3|Tense=Past|VerbForm=Fin"
IMP3 = "Mood=Ind|Number=Sing|Person=3|Tense=Imp|VerbForm=Fin"


def tokens(*rows):
    return [to_token(list(r)) for r in rows]


# "Fue una noche. Llovía para horas." -> two aspect forms, one por/para.
SENTENCE = tokens(
    ("Fue", "ser", "AUX", PAST3, 0, 1),
    ("una", "uno", "DET", "", 0, 1),
    ("noche", "noche", "NOUN", "", 0, 0),
    (".", ".", "PUNCT", "", 0, 1),
    ("Llovía", "llover", "VERB", IMP3, 1, 1),
    ("para", "para", "ADP", "", 1, 1),
    ("horas", "hora", "NOUN", "", 1, 0),
    (".", ".", "PUNCT", "", 1, 0),
)


class FakeScorer:
    """Scores a text by fixed log-probabilities, so the rule can be checked without models."""

    def __init__(self, scores: dict[str, float]):
        self.scores = scores

    def score(self, texts):
        return [self.scores.get(t, 0.0) for t in texts]


def test_the_frozen_rule_is_what_was_measured():
    # Changing these needs a new RULE_VERSION and a new dev/held-out measurement (§24).
    assert RULE_VERSION == "lm-rule/v1"
    assert RULES["es"]["por_para"].models == (BETO,) and RULES["es"]["por_para"].threshold == 2.5
    assert RULES["es"]["pret_imp"].models == (QWEN, BETO) and RULES["es"]["pret_imp"].threshold == 3.75
    assert (QWEN.slug, BETO.slug) == ("causal_Qwen_Qwen2.5_1.5B", "mlm_dccuchile_bert_base_spanish_wwm_cased")


def test_flagged_needs_every_model_past_the_threshold():
    rule = RULES["es"]["pret_imp"]
    assert flagged(rule, {QWEN: 4.0, BETO: 3.75})
    assert not flagged(rule, {QWEN: 9.0, BETO: 3.7})


def test_pairs_for_swaps_every_target_form():
    pack, concepts = load_language("es"), concepts_for("es")
    pairs, unswappable = pairs_for(SENTENCE, pack.concept("pret_imp"), concepts["pret_imp"])
    assert [(p.form, p.alternative) for p in pairs] == [("Fue", "Era"), ("Llovía", "Llovió")]
    assert pairs[0].variant == "Era una noche. Llovía para horas."
    assert unswappable == 0
    pairs, _ = pairs_for(SENTENCE, pack.concept("por_para"), concepts["por_para"])
    assert [(p.index, p.variant) for p in pairs] == [(5, "Fue una noche. Llovía por horas.")]


def test_detector_flags_the_word_the_models_prefer_to_swap():
    detector = Detector("es")
    original, era, llovio = (
        "Fue una noche. Llovía para horas.",
        "Era una noche. Llovía para horas.",
        "Fue una noche. Llovió para horas.",
    )
    # Both models prefer "Era" by more than 3.75 nats; only Qwen prefers "Llovió".
    detector._scorers[QWEN] = FakeScorer({original: -50.0, era: -45.0, llovio: -40.0})
    detector._scorers[BETO] = FakeScorer({original: -60.0, era: -56.0, llovio: -61.0})
    d = detector.detect_tokens(SENTENCE, "pret_imp")
    assert d.incorrect
    assert [f.flagged for f in d.forms] == [True, False]
    assert d.flag.pair.alternative == "Era"
    assert d.flag.margins == {QWEN.slug: 5.0, BETO.slug: 4.0}
    assert (d.version, d.models) == ("lm-rule/v1", [QWEN.slug, BETO.slug])


def test_detector_on_a_response_with_no_target_form():
    detector = Detector("es")
    d = detector.detect_tokens(tokens(("Hola", "hola", "INTJ", "", 0, 0)), "por_para")
    assert (d.forms, d.incorrect, d.flag) == ([], False, None)
