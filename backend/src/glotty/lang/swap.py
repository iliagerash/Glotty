from glotty.lang.conjugate import other_aspect
from glotty.lang.morph import Token
from glotty.language import ConceptSpec


def _match_case(word: str, like: str) -> str:
    return word[0].upper() + word[1:] if like[0] == like[0].upper() else word


def swap_form(spec: ConceptSpec, t: Token) -> str | None:
    """
    The counterpart of one target form, or None if this concept can't make a
    safe swap: the other word of a word-swap concept (por <-> para), or the
    same verb in the other aspect for preterite/imperfect (glotty.lang.conjugate).
    Used for minimal pairs (the detector) and error injection.
    """
    if spec.detector == "word-swap":
        others = [w for w in spec.words if w.lower() != t.text.lower()]
        return _match_case(others[0], t.text) if len(others) == 1 else None
    # feature-swap: only preterite <-> imperfect is generated so far.
    if spec.feature != "Tense" or "Past" not in spec.values or "Imp" not in spec.values:
        return None
    try:
        person = int(t.feats.get("Person", ""))
    except ValueError:
        return None
    num = t.feats.get("Number")
    if person not in (1, 2, 3) or num not in ("Sing", "Plur"):
        return None
    form = other_aspect(t.lemma, t.feats.get("Tense", ""), person, num)
    return _match_case(form, t.text) if form and form.lower() != t.text.lower() else None
