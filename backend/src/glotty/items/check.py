"""
The synchronous verdict (§22): a learner's answer to an item, checked against
the key stored with it, in milliseconds and without a model call.

    correct    an accepted answer
    incorrect  a distractor; carries the code that choice reveals
    unscored   anything else (a typo, another verb, more than one word): never
               shown as wrong; the asynchronous evaluator reads it (step 4)

Missing accents are forgiven when the folded spelling matches exactly one keyed
form (llegue for llegué), with a note. In a cloze for a verb, an answer that
matches no keyed form is read by spaCy: the item's verb in the keyed aspect
but another person is correct for the concept (with a note), in the
distractor's aspect incorrect.
"""

import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import Literal

from glotty.items import Item, blank_offset, token_at
from glotty.lang.concepts import Concept, concepts_for
from glotty.lang.morph import Token, fold
from glotty.language import load_language

SYNC_VERSION = "key/v1"
SyncEvaluation = Literal["correct", "incorrect", "unscored"]
# Punctuation a learner may type around a one-word answer.
_EDGES = " \t\n.,;:!?¡¿\"'«»“”‘’()"


@dataclass(frozen=True)
class Check:
    evaluation: SyncEvaluation
    diagnosis_code: str | None = None
    # For the learner: a forgiven accent, or a right aspect in the wrong form.
    note: str | None = None
    version: str = SYNC_VERSION


def normalize(s: str) -> str:
    return unicodedata.normalize("NFC", s).strip(_EDGES).lower()


@cache
def _concept(language: str, key: str) -> tuple[Concept, str | None]:
    """The concept's target test, and the feature its forms differ in (None for a word swap)."""
    spec = load_language(language).concept(key)
    return concepts_for(language)[key], getattr(spec, "feature", None)


def _keyed(item: Item) -> list[tuple[str, str | None]]:
    """(form, code) for every keyed form: code None for an accepted answer."""
    return [(a, None) for a in item.answers] + [(d.form, d.code) for d in item.distractors]


def _verdict(code: str | None, note: str | None = None) -> Check:
    return Check("correct", None, note) if code is None else Check("incorrect", code, note)


def check(item: Item, response: str, analyze: Callable[[str], list[Token]] | None = None) -> Check:
    """
    The verdict for one answer. `analyze` annotates a text (spaCy, glotty.lang.morph);
    without it a cloze answer that matches no keyed form is unscored.
    """
    answer = normalize(response)
    if not answer:
        return Check("unscored", note="No answer.")
    keyed = _keyed(item)
    for form, code in keyed:
        if answer == normalize(form):
            return _verdict(code)
    folded = [(form, code) for form, code in keyed if fold(answer) == fold(form)]
    if len(folded) == 1:
        form, code = folded[0]
        return _verdict(code, f"Watch the accent: {form}.")
    if folded or not analyze or not item.lemma or not item.values or " " in answer:
        return Check("unscored")
    return _by_morphology(item, response.strip(_EDGES), analyze)


def _by_morphology(item: Item, word: str, analyze: Callable[[str], list[Token]]) -> Check:
    text = item.text(word)
    tokens = analyze(text)
    i = token_at(tokens, text, blank_offset(item))
    if i is None:
        return Check("unscored")
    t = tokens[i]
    concept, feature = _concept(item.language, item.concept)
    if not feature or fold(t.lemma) != fold(item.lemma or "") or not concept.is_target(t):
        return Check("unscored")
    value = t.feats.get(feature)
    for form, code in _keyed(item):
        if item.values.get(form) == value:
            if code is None:
                return Check("correct", None, f"Right tense; the form here is {form}.")
            return Check("incorrect", code, f"The form here is {item.answers[0]}.")
    return Check("unscored")
