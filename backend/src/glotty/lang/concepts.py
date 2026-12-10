"""
A grammar concept as the data pipeline sees it (Workflow v2): which tokens are
its target forms, and how to read a corrector's change to them. Built from a
spec in the language pack (data/languages/<code>/language.json) by one of two
generic detectors, both reading Universal Dependencies features from spaCy
(glotty.lang.morph), not spelling. The correction decides the label; anything
a concept cannot read cleanly is "unreadable" and the sentence is not used for
it.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from glotty.lang.align import Op
from glotty.lang.morph import Token, fold
from glotty.language import ConceptSpec, FeatureSwapSpec, WordSwapSpec, load_language


@dataclass(frozen=True)
class Finding:
    concept: str
    # The learner's form and the corrector's.
    from_: str
    to: str


@dataclass
class Reading:
    """
    What one change means for a concept: errors found, target forms the change
    confirmed (kept: e.g. habló -> hablé fixes the person but keeps the
    preterite), or unreadable (the change can't be read as right or wrong for
    this concept, so the sentence is not used).
    """

    findings: list[Finding] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    unreadable: bool = False


@dataclass(frozen=True)
class Concept:
    # Short key, e.g. "pret_imp"; unique within a language.
    key: str
    # The taxonomy cluster the evaluator reports (concept_ids), e.g. "es.gram.aspect.pret_imp".
    cluster: str
    is_target: Callable[[Token], bool]
    # A corrector's change, read for this concept.
    read: Callable[[Op], Reading]


def _feature_swap(spec: FeatureSwapSpec) -> Concept:
    """
    feature-swap, read on the target forms inside each change. Forms outside the
    spec (conditional Mood=Cnd, future Tense=Fut) are not targets, so they can't
    be mistaken for it. With exactly one target on each side:
      - same lemma, values swapped (e.g. preterite Tense=Past <-> imperfect
        Tense=Imp): an error, also inside a wider rewrite (necesité a ser
        enfocado -> necesitaba estar concentrado);
      - value kept (habló -> hablé fixes the person; era -> estaba fixes
        ser/estar): the learner's choice is confirmed;
      - another lemma and the value changed (fue -> estaba): two errors mixed,
        unreadable.
    A target the corrector inserted where the learner wrote no word of that kind
    is ignored (the learner made no choice); one replacing a non-target word of
    that kind (hay -> había: a tense error) is unreadable, and so is a deleted
    target or several targets in one change.
    """

    def value(t: Token) -> str | None:
        if t.pos not in spec.pos:
            return None
        if any(t.feats.get(k) != v for k, v in spec.require.items()):
            return None
        v = t.feats.get(spec.feature)
        return v if v in spec.values else None

    def read(op: Op) -> Reading:
        if op.kind != "change":
            return Reading()
        lt = [t for t in op.learner if value(t)]
        ct = [t for t in op.corrected if value(t)]
        if len(lt) == 1 and len(ct) == 1:
            learner, corrected = lt[0], ct[0]
            if value(learner) == value(corrected):
                return Reading(kept=[learner.text])
            if fold(learner.lemma) == fold(corrected.lemma):
                return Reading(findings=[Finding(spec.key, learner.text, corrected.text)])
            return Reading(unreadable=True)
        if not lt and not ct:
            return Reading()
        # Corrector inserted a target: ignored unless it replaced a learner word of that kind.
        if not lt:
            return Reading(unreadable=any(t.pos in spec.pos for t in op.learner))
        return Reading(unreadable=True)

    return Concept(spec.key, spec.cluster, lambda t: value(t) is not None, read)


def _word_swap(spec: WordSwapSpec) -> Concept:
    """
    word-swap: a finding is a one-word swap between two words of the set (e.g.
    por <-> para). A target the corrector dropped, or replaced with a word
    outside the set, is often a matter of style, so the sentence is not used
    either way. A target the corrector only inserted (the learner wrote nothing
    there) is ignored: the learner made no choice.
    """
    words = {fold(w) for w in spec.words}

    def is_target(t: Token) -> bool:
        return fold(t.text) in words and t.pos not in spec.exclude_pos

    def read(op: Op) -> Reading:
        if op.kind != "change":
            return Reading()
        touches = any(is_target(t) for t in op.learner) or (
            any(is_target(t) for t in op.corrected) and len(op.learner) > 0
        )
        if not touches:
            return Reading()
        if (
            len(op.learner) == 1
            and len(op.corrected) == 1
            and is_target(op.learner[0])
            and is_target(op.corrected[0])
            and fold(op.learner[0].text) != fold(op.corrected[0].text)
        ):
            return Reading(findings=[Finding(spec.key, op.learner[0].text, op.corrected[0].text)])
        return Reading(unreadable=True)

    return Concept(spec.key, spec.cluster, is_target, read)


def build_concept(spec: ConceptSpec) -> Concept:
    if spec.detector == "feature-swap":
        return _feature_swap(spec)
    return _word_swap(spec)


def concepts_for(language: str) -> dict[str, Concept]:
    """A language's concepts by key."""
    return {s.key: build_concept(s) for s in load_language(language).concepts}


@dataclass
class SentenceReading:
    findings: list[Finding]
    unreadable: bool
    # Target forms the corrector left as written or confirmed.
    untouched: list[str]


def read_sentence(concept: Concept, ops: list[Op]) -> SentenceReading:
    """What a corrector did to one sentence, for one concept."""
    read = [concept.read(op) for op in ops]
    untouched = [t.text for op in ops if op.kind == "equal" for t in op.learner if concept.is_target(t)]
    untouched += [k for r in read for k in r.kept]
    return SentenceReading([f for r in read for f in r.findings], any(r.unreadable for r in read), untouched)


@dataclass
class WindowLabel:
    kind: Literal["error", "correct"]
    findings: list[Finding]
    untouched: list[str]


def label_window(concept: Concept, context: list[Op], current: list[Op]) -> WindowLabel | None:
    """
    Labels a two-sentence item (context + current) for one concept, as the
    evaluator sees it: the whole response. An error in either sentence makes it
    an error; no error and at least one confirmed target form makes it correct.
    None when the concept can't read either sentence or the item has no target
    form.
    """
    a = read_sentence(concept, context)
    b = read_sentence(concept, current)
    if a.unreadable or b.unreadable:
        return None
    findings = a.findings + b.findings
    untouched = a.untouched + b.untouched
    if findings:
        return WindowLabel("error", findings, untouched)
    return WindowLabel("correct", [], untouched) if untouched else None
