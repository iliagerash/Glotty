"""
The synchronous path's budget (§22, the plan's step 3 exit): p95 under 200 ms.
Times glotty.items.check on synthetic answers to the kept items: the key, the
distractor, each without accents or in capitals, a typo, and for a verb the
keyed aspect in another person (the last two go through spaCy).
"""

import statistics
import time

from glotty.items import Item, read_item_file
from glotty.items.check import check
from glotty.lang.conjugate import imperfect, preterite
from glotty.lang.morph import annotate, fold
from glotty.language import load_language


def responses(item: Item) -> list[str]:
    answer, distractor = item.answers[0], item.distractors[0].form
    out = [answer, distractor, fold(answer), answer.upper(), fold(distractor), answer[:-1] or answer]
    if item.lemma and item.values:
        conjugate = imperfect if item.values.get(answer) == "Imp" else preterite
        for person, num in ((1, "Sing"), (3, "Plur")):
            form = conjugate(item.lemma, person, num)
            if form and form != answer:
                out.append(form)
    return out


def speed(language: str = "es", n: int = 1000) -> dict[str, float]:
    """Milliseconds per answer: p50, p95, max over n synthetic answers (spaCy loaded first)."""
    pack = load_language(language)
    items = [i for spec in pack.concepts for i in read_item_file(language, spec.key)]
    if not items:
        raise SystemExit("No items yet: run `glotty items generate` first.")
    cases = [(i, r) for i in items for r in responses(i)]
    cases = (cases * (n // len(cases) + 1))[:n]

    def analyze(text: str):
        return annotate([text], pack.spacy_model)[0]

    analyze("Hola.")  # load the model outside the timing
    times, verdicts = [], {}
    for item, response in cases:
        started = time.perf_counter()
        result = check(item, response, analyze if "cloze" in item.formats else None)
        times.append((time.perf_counter() - started) * 1000)
        verdicts[result.evaluation] = verdicts.get(result.evaluation, 0) + 1
    times.sort()
    print("Verdicts: " + ", ".join(f"{k} {v}" for k, v in sorted(verdicts.items())))
    return {
        "p50": statistics.median(times),
        "p95": times[int(0.95 * (len(times) - 1))],
        "max": times[-1],
    }
