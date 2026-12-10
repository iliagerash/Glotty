"""
A concept's anchor sets from a learner corpus (Workflow v2): learner sentences
labelled by a native corrector, not by a model. Ported from
scripts/anchor-import.ts.

Students are split once per corpus (student_split): held-out students give
model_labels/anchor-<lang>-<key>.jsonl, dev students
anchor-<lang>-<key>-dev.jsonl. Only students with the given L1 among their
first languages, at the given level. Each item is a learner sentence with the
one before it as context, labelled as a whole (label_window). Samples up to
per_kind errors and as many correct items as errors found, deterministically;
items of one essay never share a sentence. Items are source "learner"; dev
items are pinned to dev.
"""

import hashlib
from datetime import UTC, datetime

from glotty.corpora import Candidate, candidates, corpus, student_split
from glotty.gold.store import add_items, item_id_for, normalize_response, read_items, write_model_labels
from glotty.lang.concepts import concepts_for
from glotty.progress import progress


def now_iso() -> str:
    """The time as JavaScript's toISOString writes it (milliseconds, Z)."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def changes(c: Candidate) -> str:
    return "; ".join(f"{f.from_} -> {f.to}" for f in c.findings)


def sample(cands: list[Candidate], n: int) -> list[Candidate]:
    """
    Deterministic sample, ordered by a hash. Items of one essay may not share
    a sentence: each sentence is in two overlapping windows, so this counts
    each error once while keeping separate errors of the same essay.
    """

    def key(c: Candidate) -> str:
        return hashlib.sha256(f"{c.essay.id}|{c.response}".encode()).hexdigest()

    used: set[str] = set()
    out = []
    for c in sorted(cands, key=key):
        sentences = (f"{c.essay.id}:{c.sentence - 1}", f"{c.essay.id}:{c.sentence}")
        if any(s in used for s in sentences):
            continue
        used.update(sentences)
        out.append(c)
        if len(out) == n:
            break
    return out


def import_anchors(
    concept: str,
    split: str = "heldout",
    corpus_key: str = "cowsl2h",
    l1: str = "en",
    level: str = "B1",
    per_kind: int = 40,
    dry_run: bool = False,
) -> None:
    source = corpus(corpus_key)
    concepts = concepts_for(source.language)
    if concept not in concepts:
        raise ValueError(f"concept must be one of {', '.join(concepts)} (language {source.language})")
    if split not in ("heldout", "dev"):
        raise ValueError("split must be heldout or dev")
    target = concepts[concept]
    name = f"anchor-{source.language}-{concept}{'-dev' if split == 'dev' else ''}"

    split_of_student = student_split(source)
    # A sentence that is already a gold item from elsewhere (a v1 anchor set, another
    # import) is skipped: reusing it would carry over its split and its history.
    # Items with the same origin are this import's own, so re-running is safe.
    existing = {normalize_response(i["response"]): i.get("origin") for i in read_items()}

    def fresh(c: Candidate) -> bool:
        key = normalize_response(c.response)
        return key not in existing or existing[key] == source.origin(c.essay)

    essays = [
        e for e in source.read_essays() if l1 in e.l1 and e.level == level and split_of_student(e.student) == split
    ]
    bar = progress(len(essays), f"reading {split} essays")
    found: list[Candidate] = []
    for e in essays:
        found += [c for c in candidates(e, target) if fresh(c)]
        bar.tick()
    bar.done()
    errors = [c for c in found if c.kind == "error"]
    correct = [c for c in found if c.kind == "correct"]
    print(
        f"{source.language}/{concept}, {split} students ({len(essays)} essays): "
        f"{len(errors)} error candidates, {len(correct)} correct candidates."
    )
    # Balanced: as many correct items as errors found, so a scarce concept isn't swamped by correct ones.
    picked_errors = sample(errors, per_kind)
    picked = picked_errors + sample(correct, len(picked_errors))

    if dry_run:
        for c in picked:
            what = changes(c) or f"kept: {', '.join(c.untouched)}"
            print(f"[{c.kind}] {c.response}\n    {what}")
        return

    now = now_iso()
    items = [
        {
            "id": item_id_for("cows", c.response),
            "prompt": c.essay.prompt,
            "response": c.response,
            "source": "learner",
            "origin": source.origin(c.essay),
            **({"split": "dev"} if split == "dev" else {}),
            "created_at": now,
        }
        for c in picked
    ]
    added = add_items(items)  # type: ignore[arg-type]
    known = {i["id"] for i in read_items()}
    labels = [
        {
            "item_id": item["id"],
            "annotator": name,
            "evaluation": "correct" if c.kind == "correct" else "incorrect",
            "diagnosis_code": None,
            "confidence": 3,
            "notes": f"instructor kept: {', '.join(c.untouched)}"
            if c.kind == "correct"
            else f"instructor corrected: {changes(c)}",
            "rationale": f"{source.name} essay {c.essay.id}, {concept}, native correction{'s (all agree)' if len(c.essay.corrections) > 1 else ''}.",
            "annotated_at": now,
        }
        for c, item in zip(picked, items, strict=True)
        if item["id"] in known
    ]
    write_model_labels(name, labels)  # type: ignore[arg-type]
    print(f"Added {len(added)} items; {len(labels)} labels in model_labels/{name}.jsonl.")
