from glotty.lang.conjugate import imperfect, other_aspect, preterite
from glotty.lang.morph import to_token
from glotty.lang.swap import swap_form
from glotty.language import load_language


def test_imperfect_regular_and_the_three_irregular_verbs():
    assert imperfect("hablar", 1, "Sing") == "hablaba"
    assert imperfect("comer", 1, "Plur") == "comíamos"
    assert imperfect("vivir", 3, "Plur") == "vivían"
    assert imperfect("ser", 3, "Sing") == "era"
    assert imperfect("ir", 1, "Plur") == "íbamos"
    assert imperfect("ver", 2, "Sing") == "veías"


def test_preterite_regular_spelling_changes_vowel_stems():
    assert preterite("hablar", 3, "Sing") == "habló"
    assert preterite("buscar", 1, "Sing") == "busqué"
    assert preterite("llegar", 1, "Sing") == "llegué"
    assert preterite("empezar", 1, "Sing") == "empecé"
    assert preterite("comer", 3, "Plur") == "comieron"
    assert preterite("vivir", 1, "Sing") == "viví"
    assert preterite("leer", 3, "Sing") == "leyó"
    assert preterite("leer", 2, "Sing") == "leíste"
    assert preterite("construir", 3, "Plur") == "construyeron"


def test_preterite_irregulars_and_ir_stem_changes():
    assert preterite("tener", 1, "Sing") == "tuve"
    assert preterite("decir", 3, "Plur") == "dijeron"
    assert preterite("hacer", 3, "Sing") == "hizo"
    assert preterite("ir", 3, "Sing") == "fue"
    assert preterite("pedir", 3, "Sing") == "pidió"
    assert preterite("dormir", 3, "Plur") == "durmieron"
    assert preterite("pedir", 1, "Sing") == "pedí"


def test_unknown_ir_verbs_that_might_stem_change_are_skipped_in_the_3rd_person():
    assert preterite("medir", 3, "Sing") == "midió"
    assert preterite("xenferir", 3, "Sing") is None
    assert preterite("vivir", 3, "Sing") == "vivió"


def test_other_aspect_swaps_preterite_and_imperfect():
    assert other_aspect("caminar", "Past", 3, "Sing") == "caminaba"
    assert other_aspect("estar", "Imp", 1, "Sing") == "estuve"


def test_swap_form_keeps_case_and_skips_what_it_cannot_conjugate():
    pack = load_language("es")
    pret_imp, por_para = pack.concept("pret_imp"), pack.concept("por_para")
    fue = to_token(["Fue", "ser", "AUX", "Mood=Ind|Number=Sing|Person=3|Tense=Past|VerbForm=Fin", 0, 1])
    assert swap_form(pret_imp, fue) == "Era"
    no_person = to_token(["fue", "ser", "AUX", "Mood=Ind|Tense=Past|VerbForm=Fin", 0, 1])
    assert swap_form(pret_imp, no_person) is None
    assert swap_form(por_para, to_token(["Para", "para", "ADP", "", 0, 1])) == "Por"
