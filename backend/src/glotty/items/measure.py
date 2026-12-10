"""
The detector on practice items: does the frozen rule (glotty.detect.rule)
catch a wrong option written into a passage whose context fixes the meaning,
and does it leave the keyed answer alone? Free essays give pret_imp only 26%
recall on held-out; items are the activities Glotty will actually score.

Each item is scored twice, with the answer and with the distractor in the
blank. Per model, margin = log P(answer text) - log P(distractor text):

    caught            a learner who wrote the distractor is flagged: every model's margin >= threshold
    false accusation  a learner who wrote the answer is flagged: every model's -margin >= threshold

This is exactly what the detector decides on the blank (the distractor is the
blank's swap, and swaps back to the answer: glotty.items.generate checks it).
Scores are cached in data/items/<lang>/scores-<concept>.jsonl, by rule
version; re-runs score only new items.
"""

from collections import Counter
from dataclasses import dataclass

from glotty.detect import Detector
from glotty.detect.rule import RULE_VERSION, rule_for
from glotty.gold.store import append_jsonl, read_jsonl
from glotty.items import Item, items_dir, read_item_file


@dataclass
class Scored:
    item: Item
    # Model slug -> log P(answer text) - log P(distractor text).
    margins: dict[str, float]
    caught: bool
    false_accusation: bool


def scores_file(language: str, concept: str):
    return items_dir(language) / f"scores-{concept}.jsonl"


def measure(language: str, concept: str, device: str = "cpu", dtype: str = "float32") -> list[Scored]:
    from glotty.progress import progress

    rule = rule_for(language, concept)
    items = [i for i in read_item_file(language, concept) if len(i.distractors) == 1]
    file = scores_file(language, concept)
    cached = {r["id"]: r["margins"] for r in read_jsonl(file) if r["rule"] == RULE_VERSION}
    todo = [i for i in items if i.id not in cached]
    print(f"{concept}: {len(items)} items, {len(todo)} to score with {RULE_VERSION} ({len(cached)} cached).")
    if todo:
        detector = Detector(language, device=device, dtype=dtype)
        bar = progress(len(todo), "scored")
        for item in todo:
            texts = [item.text(item.answers[0]), item.text(item.distractors[0].form)]
            margins = {}
            for ref in rule.models:
                answer, distractor = detector.scorer(ref).score(texts)
                margins[ref.slug] = answer - distractor
            append_jsonl(file, [{"id": item.id, "rule": RULE_VERSION, "margins": margins}])
            cached[item.id] = margins
            bar.tick()
        bar.done()
    slugs = [m.slug for m in rule.models]
    out = []
    for item in items:
        margins = cached[item.id]
        out.append(
            Scored(
                item,
                margins,
                caught=all(margins[s] >= rule.threshold for s in slugs),
                false_accusation=all(-margins[s] >= rule.threshold for s in slugs),
            )
        )
    return out


def report(concept: str, scored: list[Scored]) -> str:
    def pct(a: int, b: int) -> str:
        return f"{a}/{b} ({round(100 * a / b) if b else 0}%)"

    n = len(scored)
    lines = [
        f"## {concept}: {RULE_VERSION} on {n} practice items",
        "",
        f"- Wrong option caught: {pct(sum(s.caught for s in scored), n)}",
        f"- Keyed answer flagged (false accusations): {pct(sum(s.false_accusation for s in scored), n)}",
        "",
        "| Code | Items | Caught | False accusations |",
        "|---|---|---|---|",
    ]
    by_code: dict[str, list[Scored]] = {}
    for s in scored:
        by_code.setdefault(s.item.code, []).append(s)
    for code in sorted(by_code):
        group = by_code[code]
        caught = sum(s.caught for s in group)
        false = sum(s.false_accusation for s in group)
        lines.append(f"| {code} | {len(group)} | {pct(caught, len(group))} | {false} |")
    directions = Counter()
    for s in scored:
        if s.item.values:
            key = f"answer {s.item.values.get(s.item.answers[0])}"
            directions[(key, "n")] += 1
            directions[(key, "caught")] += s.caught
    if directions:
        lines.append("")
        for key in sorted({k for k, _ in directions}):
            lines.append(f"- {key}: caught {pct(directions[(key, 'caught')], directions[(key, 'n')])}")
    accused = [s for s in scored if s.false_accusation]
    if accused:
        lines += ["", "False accusations (keyed answer flagged):"]
        for s in accused:
            lines.append(f"- {s.item.id} {s.item.code}: {s.item.text(s.item.answers[0])} ({s.margins})")
    return "\n".join(lines)
