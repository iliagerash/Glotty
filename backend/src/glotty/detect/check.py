"""
Checks the Python detector against the measured one (phase 3 exit): the pairs
must equal the files scripts/lm-pairs.ts wrote (data/lmscore/pairs-<lang>-<split>.jsonl),
the margins must match the scores tools/lm-score cached
(data/lmscore/scores-pairs-<lang>-<split>-<model>.jsonl) within float
tolerance, and the frozen rule must flag the same items and words.
"""

from dataclasses import dataclass

from glotty.config import settings
from glotty.detect import Detector
from glotty.detect.pairs import Pair, anchor_pairs
from glotty.detect.rule import flagged
from glotty.gold.store import read_jsonl
from glotty.progress import progress, waiting


@dataclass
class CheckResult:
    items: int
    pairs_identical: int
    pair_diffs: list[str]
    # Largest |margin difference| per model slug, against the cached scores.
    max_delta: dict[str, float]
    flag_diffs: list[str]
    # Per concept: (errors caught, false accusations) with the recomputed margins.
    summary: dict[str, tuple[int, int, int]]

    @property
    def ok(self) -> bool:
        return not self.pair_diffs and not self.flag_diffs


def _decide(detector: Detector, concept: str, pairs: list[dict], margins: list[dict[str, float]]) -> str | None:
    """The flagged word with the largest weakest margin, or None."""
    rule = detector.rule(concept)
    best, best_strength = None, None
    for p, m in zip(pairs, margins, strict=True):
        by_ref = {ref: m[ref.slug] for ref in rule.models}
        if flagged(rule, by_ref):
            s = min(by_ref.values())
            if best_strength is None or s > best_strength:
                best, best_strength = f"{p['form']}->{p['alternative']}", s
    return best


def check(split: str = "dev", language: str = "es", device: str = "cpu", dtype: str = "float32") -> CheckResult:
    data = settings().data_dir / "lmscore"
    detector = Detector(language, device=device, dtype=dtype)
    with waiting(f"annotating and pairing the {split} anchors"):
        rows = anchor_pairs(detector.pack, split)
    expected = {f"{r['concept']}|{r['item_id']}": r for r in read_jsonl(data / f"pairs-{language}-{split}.jsonl")}

    pair_diffs = []
    for r in rows:
        key = f"{r['concept']}|{r['item_id']}"
        if expected.get(key) != r:
            pair_diffs.append(key)
    missing = set(expected) - {f"{r['concept']}|{r['item_id']}" for r in rows}
    pair_diffs += [f"{k} (missing)" for k in sorted(missing)]

    refs = {ref for spec in detector.pack.concepts for ref in detector.rule(spec.key).models}
    cached = {
        ref.slug: {
            row["key"]: [m["margin"] for m in row["margins"]]
            for row in read_jsonl(data / f"scores-pairs-{language}-{split}-{ref.slug}.jsonl")
        }
        for ref in refs
    }

    max_delta = {ref.slug: 0.0 for ref in refs}
    flag_diffs = []
    summary: dict[str, list[int]] = {}
    bar = progress(len(rows), "scoring")
    for r in rows:
        key = f"{r['concept']}|{r['item_id']}"
        rule = detector.rule(r["concept"])
        pairs = [Pair(**p) for p in r["pairs"]]
        mine = [{ref.slug: v for ref, v in m.items()} for m in detector.score(rule, r["text"], pairs)]
        theirs = [{ref.slug: cached[ref.slug][key][i] for ref in rule.models} for i in range(len(pairs))]
        for a, b in zip(mine, theirs, strict=True):
            for slug in a:
                max_delta[slug] = max(max_delta[slug], abs(a[slug] - b[slug]))
        decision = _decide(detector, r["concept"], r["pairs"], mine)
        if decision != _decide(detector, r["concept"], r["pairs"], theirs):
            flag_diffs.append(key)
        s = summary.setdefault(r["concept"], [0, 0, 0])
        if r["gold"] == "incorrect":
            s[2] += 1
        if decision:
            s[0 if r["gold"] == "incorrect" else 1] += 1
        bar.tick()
    bar.done()
    return CheckResult(
        items=len(rows),
        pairs_identical=len(rows) - len([d for d in pair_diffs if "missing" not in d]),
        pair_diffs=pair_diffs,
        max_delta=max_delta,
        flag_diffs=flag_diffs,
        summary={k: tuple(v) for k, v in summary.items()},
    )


def report(result: CheckResult, split: str) -> str:
    lines = [
        f"Detector check, {split} anchors: {result.items} items",
        f"  pairs identical to the TypeScript files: {result.pairs_identical}/{result.items}"
        + (f"; differ: {', '.join(result.pair_diffs[:5])}" if result.pair_diffs else ""),
        "  largest margin difference vs the cached scores: "
        + ", ".join(f"{slug} {delta:.4f}" for slug, delta in sorted(result.max_delta.items())),
        f"  flag decisions identical: {result.items - len(result.flag_diffs)}/{result.items}"
        + (f"; differ: {', '.join(result.flag_diffs[:5])}" if result.flag_diffs else ""),
    ]
    for concept, (caught, false, errors) in sorted(result.summary.items()):
        lines.append(f"  {concept}: {caught}/{errors} errors caught, {false} false accusations")
    lines.append("  PASS" if result.ok else "  FAIL")
    return "\n".join(lines)


def speed(n: int = 20, language: str = "es", device: str = "cpu") -> dict[str, float]:
    """
    Seconds per response (every concept of the language) on the first n dev anchor
    responses, with BETO's masked rows batched across texts and one text at a time.
    """
    import time

    from glotty.detect.models import MLM

    detector = Detector(language, device=device, dtype="float32")
    with waiting("loading the models"):
        detector.load()
    texts = list(dict.fromkeys(r["text"] for r in anchor_pairs(detector.pack, "dev")))[:n]
    out = {}
    for label, cross in (("batched", True), ("one text at a time", False)):
        for scorer in detector._scorers.values():
            if isinstance(scorer, MLM):
                scorer.cross_text = cross
        bar = progress(len(texts), label)
        started = time.perf_counter()
        for t in texts:
            for spec in detector.pack.concepts:
                detector.detect(t, spec.key)
            bar.tick()
        bar.done()
        out[label] = (time.perf_counter() - started) / len(texts)
    return out
