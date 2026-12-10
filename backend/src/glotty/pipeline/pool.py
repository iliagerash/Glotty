"""
A training pool from a learner corpus (Workflow v2), labelled by its native
corrections with the same concept detectors as the anchor sets. Ported from
scripts/train-export.ts. The explainer bench and the taxonomy drafts read it.

Training students only (student_split), so no student is in an anchor set.
Wider than the anchor sets on purpose: every level and every L1, all of an
essay's corrections (an item they label differently is left out), and an
error in the context sentence counts. Within an essay, items never share a
sentence, so each correction appears once; errors are chosen before correct
items. Error items with more than one correction are left out: they have no
single right code. For each concept, keeps every error and a deterministic
sample of `correct` items with untouched target forms. Writes
data/train/<corpus>-pool.jsonl.
"""

import hashlib
from collections import Counter

from glotty.config import settings
from glotty.corpora import candidates, corpus, student_split
from glotty.gold.store import item_id_for, normalize_response, read_items, write_jsonl
from glotty.lang.concepts import concepts_for
from glotty.progress import progress


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def export_pool(corpus_key: str = "cowsl2h", correct: int = 450) -> list[dict]:
    source = corpus(corpus_key)
    split = student_split(source)
    essays = [e for e in source.read_essays() if split(e.student) == "train"]
    gold = {normalize_response(i["response"]) for i in read_items()}

    pool: list[dict] = []
    for concept in concepts_for(source.language).values():
        bar = progress(len(essays), f"{concept.key}: reading training essays")
        by_key: dict[str, dict] = {}
        multi = 0
        for e in essays:
            # Errors first, then correct items, each in hash order; skip windows sharing a sentence.
            ordered = sorted(candidates(e, concept), key=lambda c: (c.kind != "error", _hash(c.response)))
            used: set[int] = set()
            for c in ordered:
                if c.sentence in used or c.sentence - 1 in used:
                    continue
                if c.kind == "error" and len(c.findings) > 1:
                    multi += 1
                    continue
                used.update((c.sentence, c.sentence - 1))
                key = normalize_response(c.response)
                if key in gold or key in by_key:
                    continue
                by_key[key] = {
                    "id": item_id_for(f"train-{source.language}-{concept.key}", c.response),
                    "language": source.language,
                    "concept": concept.key,
                    "prompt": e.prompt,
                    "response": c.response,
                    "kind": c.kind,
                    "findings": [{"concept": f.concept, "from": f.from_, "to": f.to} for f in c.findings],
                    "untouched": c.untouched,
                    "essay": e.id,
                    "student": e.student,
                    "l1": e.l1,
                    "level": e.level,
                }
            bar.tick()
        bar.done()
        items = list(by_key.values())
        errors = [p for p in items if p["kind"] == "error"]
        kept = sorted((p for p in items if p["kind"] == "correct"), key=lambda p: _hash(p["id"]))[:correct]
        pool += errors + kept
        print(
            f"{concept.key}: {len(errors)} errors, {len(kept)} correct (of {len(items) - len(errors)}); "
            f"{multi} items with several corrections left out."
        )

    file = settings().data_dir / "train" / f"{source.key}-pool.jsonl"
    write_jsonl(file, pool)
    by_kind = dict(Counter(f"{p['concept']}/{p['kind']}" for p in pool))
    by_level = dict(Counter(p["level"] or "unknown" for p in pool))
    print(f"Pool: {len(pool)} items, by concept/kind {by_kind}, by level {by_level} -> {file}")
    return pool
