"""
Minimal pairs: every target form of a concept in a response, with the response
rewritten to use its counterpart (por <-> para; the same verb in the other
aspect). The detector scores both versions. Also builds the anchor pair files
(data/lmscore/pairs-<lang>-<split>.jsonl), as scripts/lm-pairs.ts did.
"""

import re
from collections import Counter
from dataclasses import asdict, dataclass, replace

from glotty.gold.store import read_items, read_model_labels
from glotty.lang.concepts import Concept, concepts_for
from glotty.lang.morph import Token, annotate, text_of
from glotty.lang.swap import swap_form
from glotty.language import ConceptSpec, LanguagePack


@dataclass(frozen=True)
class Pair:
    # Position of the form among the response's tokens.
    index: int
    form: str
    alternative: str
    # The response with the form replaced by its alternative.
    variant: str


def pairs_for(tokens: list[Token], spec: ConceptSpec, concept: Concept) -> tuple[list[Pair], int]:
    """The response's minimal pairs for one concept, and how many target forms could not be swapped."""
    pairs, unswappable = [], 0
    for i, t in enumerate(tokens):
        if not concept.is_target(t):
            continue
        alt = swap_form(spec, t)
        if not alt:
            unswappable += 1
            continue
        variant = text_of([replace(x, text=alt) if j == i else x for j, x in enumerate(tokens)])
        pairs.append(Pair(i, t.text, alt, variant))
    return pairs, unswappable


def _kind(evaluation: str, notes: str) -> str:
    """What the anchor's label rests on: a corrected error, a form the instructor kept, or a correction judged unnecessary."""
    if evaluation == "incorrect":
        return "error"
    return "changed_ok" if "but the learner's form is acceptable" in notes else "kept"


def anchor_pairs(pack: LanguagePack, split: str, unswappable: Counter | None = None) -> list[dict]:
    """
    The pair rows for a split's anchor sets, field for field as scripts/lm-pairs.ts
    wrote them. `unswappable`, if given, counts per concept the target forms the
    conjugator could not swap.
    """
    items = {i["id"]: i for i in read_items()}
    concepts = concepts_for(pack.code)
    sets = []
    for spec in pack.concepts:
        name = f"anchor-{pack.code}-{spec.key}{'-dev' if split == 'dev' else ''}"
        sets.append((spec, [lab for lab in read_model_labels(name).values() if lab["item_id"] in items]))
    ids = list(dict.fromkeys(lab["item_id"] for _, labels in sets for lab in labels))
    tokens = dict(zip(ids, annotate([items[i]["response"] for i in ids], pack.spacy_model), strict=True))
    rows = []
    for spec, labels in sets:
        for label in labels:
            toks = tokens[label["item_id"]]
            pairs, skipped = pairs_for(toks, spec, concepts[spec.key])
            if unswappable is not None:
                unswappable[spec.key] += skipped
            notes = label.get("notes") or ""
            corrected = [{"from": m[0], "to": m[1]} for m in re.findall(r"(\S+) -> (\S+?)(?:;|,|$)", notes)]
            rows.append(
                {
                    "item_id": label["item_id"],
                    "concept": spec.key,
                    "gold": label["evaluation"],
                    "kind": _kind(label["evaluation"], notes),
                    "corrected": corrected if label["evaluation"] == "incorrect" else [],
                    "notes": notes,
                    "text": text_of(toks),
                    "pairs": [asdict(p) for p in pairs],
                }
            )
    return rows
