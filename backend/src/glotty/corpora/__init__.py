"""Learner corpora with native corrections: the student split and labelled two-sentence candidates."""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from glotty.corpora.cowsl2h import cowsl2h
from glotty.corpora.types import Corpus, CorpusEssay
from glotty.gold.store import read_items, split_of
from glotty.lang.align import align_by_sentence
from glotty.lang.concepts import Concept, Finding, label_window
from glotty.lang.morph import by_sentence, is_word, js_length, text_of

__all__ = ["CORPORA", "Candidate", "Corpus", "CorpusEssay", "candidates", "corpus", "student_split"]

CORPORA: dict[str, Corpus] = {"cowsl2h": cowsl2h}


def corpus(key: str) -> Corpus:
    if key not in CORPORA:
        raise KeyError(f'Unknown corpus "{key}"; known: {", ".join(CORPORA)}')
    return CORPORA[key]


def student_split(c: Corpus) -> Callable[[str], Literal["heldout", "dev", "train"]]:
    """
    Splits a corpus's students, not essays, so no student's writing is in two
    sets: about 25% held-out, 15% dev (screening), 60% training (errors are
    scarce, so held-out gets the larger share). Students whose sentences are dev
    gold items have been used for tuning (Workflow v1 screened prompts and the
    confidence floor on them), so they never land in held-out (they go to dev
    instead). Students of the v1 held-out anchor set were only measured once, in
    aggregate, and stay eligible.
    """
    prefix = re.compile(rf"^{re.escape(c.name)} (?:essay|student) (\S+?)[,\s]")
    tuned = set()
    for item in read_items():
        if split_of(item) == "dev":
            m = prefix.match(item.get("origin") or "")
            if m:
                tuned.add(m.group(1))

    def split(student: str) -> Literal["heldout", "dev", "train"]:
        h = int.from_bytes(hashlib.sha256(f"{c.key}:{student}".encode()).digest()[:4], "big") / 0x1_0000_0000
        if h < 0.25:
            return "dev" if student in tuned else "heldout"
        return "dev" if h < 0.4 else "train"

    return split


@dataclass
class Candidate:
    concept: str
    kind: Literal["error", "correct"]
    findings: list[Finding]
    # Target forms the corrector left as written.
    untouched: list[str]
    # The context sentence and the current sentence, as the learner wrote them.
    response: str
    essay: CorpusEssay
    # Number of the current sentence in the essay; the context is the one before.
    sentence: int


def candidates(essay: CorpusEssay, concept: Concept) -> list[Candidate]:
    """
    Two-sentence items from one essay, labelled for one concept by its
    corrections (label_window). With two corrections, an item is kept only if
    both read it and agree on error vs no error.
    """
    sentences = by_sentence(essay.essay)
    aligned = [align_by_sentence(essay.essay, c) for c in essay.corrections]
    out = []
    for k in range(1, len(sentences)):
        prev, cur = sentences[k - 1], sentences[k]
        response = text_of(prev + cur)
        # Fragments, anonymisation tags (*FIRST_NAME*, *CITY*) and long passages are skipped.
        if js_length(response) > 400 or "*" in response:
            continue
        if sum(map(is_word, prev)) < 4 or sum(map(is_word, cur)) < 4:
            continue

        def ops_at(ops, n):
            return ops[n] if n < len(ops) else []

        labels = [label_window(concept, ops_at(ops, prev[0].sent), ops_at(ops, cur[0].sent)) for ops in aligned]
        if any(lab is None for lab in labels) or any(lab.kind != labels[0].kind for lab in labels):
            continue
        first = labels[0]
        out.append(Candidate(concept.key, first.kind, first.findings, first.untouched, response, essay, k))
    return out
