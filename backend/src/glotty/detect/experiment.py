"""
Setting a concept's rule (Workflow v2, step 6): the minimal-pair files for its
anchors, the margins candidate models give them, and the frozen rule's result.
Ported from scripts/lm-pairs.ts and tools/lm-score (score.py, apply_rule.py).

    glotty lm pairs --split dev        data/lmscore/pairs-<lang>-<split>.jsonl
    glotty lm score --split dev        margins per model, cached in
                                       data/lmscore/scores-pairs-<lang>-<split>-<model>.jsonl
                                       (resumable); report reports/lmscore/pairs-<lang>-<split>.md
    glotty lm rule --split heldout     the frozen rule (glotty.detect.rule) on the cached
                                       scores; report reports/lmscore/pairs-<lang>-<split>-rule.md

A threshold is chosen on dev from the score report, frozen in
glotty.detect.rule, and only then applied to held-out, once (§24).
"""

import json
import math
import time
import unicodedata
from collections import Counter
from pathlib import Path

from glotty.config import REPO_ROOT, settings
from glotty.detect.models import ModelRef, load_scorer, pick_device
from glotty.detect.pairs import anchor_pairs
from glotty.detect.rule import RULES, flagged
from glotty.gold.store import dumps, read_jsonl, write_jsonl
from glotty.language import load_language
from glotty.progress import progress, waiting

DEFAULT_MODELS = "causal:Qwen/Qwen2.5-1.5B,mlm:dccuchile/bert-base-spanish-wwm-cased"


def pairs_file(language: str, split: str) -> Path:
    return settings().data_dir / "lmscore" / f"pairs-{language}-{split}.jsonl"


def write_pairs(language: str = "es", split: str = "dev") -> Path:
    if split not in ("dev", "heldout"):
        raise ValueError("split must be dev or heldout")
    pack = load_language(language)
    skipped: Counter[str] = Counter()
    with waiting(f"annotating and pairing the {split} anchors"):
        rows = anchor_pairs(pack, split, skipped)
    for spec in pack.concepts:
        mine = [r for r in rows if r["concept"] == spec.key]
        forms = sum(len(r["pairs"]) for r in mine)
        empty = sum(not r["pairs"] for r in mine)
        print(
            f"{spec.key}: {len(mine)} items, {forms} swappable forms, {skipped[spec.key]} forms the conjugator skips, "
            f"{empty} items with no swappable form."
        )
    file = pairs_file(pack.code, split)
    write_jsonl(file, rows)
    print(f"{len(rows)} items -> {file}")
    return file


def parse_model(spec: str) -> ModelRef:
    """ "causal:<hf name>[@revision]" or "mlm:<hf name>[@revision]"; the revision defaults to main."""
    kind, _, rest = spec.partition(":")
    if kind not in ("causal", "mlm") or not rest:
        raise ValueError(f"model {spec!r}: use causal:<hf name> or mlm:<hf name>, optionally @<revision>")
    name, _, revision = rest.partition("@")
    return ModelRef(kind, name, revision or "main")  # type: ignore[arg-type]


def _key(item: dict) -> str:
    return f"{item['concept']}|{item['item_id']}"


def score_items(ref: ModelRef, items: list[dict], cache_file: Path, device: str, dtype: str) -> dict[str, dict]:
    cache: dict[str, dict] = {}
    if cache_file.exists():
        with open(cache_file, encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue  # a line cut off by an interrupted run: that item is scored again
                cache[row["key"]] = row
    todo = [it for it in items if _key(it) not in cache]
    print(f"{ref.kind}:{ref.name}: {len(todo)} items to score ({len(items) - len(todo)} cached).")
    if todo:
        started = time.monotonic()
        with waiting(f"loading {ref.name}"):
            model = load_scorer(ref, device, dtype)
        print(f"  loaded on {device} in {time.monotonic() - started:.0f}s")
        bar = progress(len(todo), "items")
        with open(cache_file, "a", encoding="utf-8") as out:
            for it in todo:
                original, *variants = model.score([it["text"]] + [p["variant"] for p in it["pairs"]])
                row = {
                    "key": _key(it),
                    "original": original,
                    "margins": [
                        {"form": p["form"], "alternative": p["alternative"], "margin": s - original}
                        for p, s in zip(it["pairs"], variants, strict=True)
                    ],
                }
                out.write(dumps(row) + "\n")
                out.flush()
                cache[row["key"]] = row
                bar.tick()
        bar.done()
    return {_key(it): cache[_key(it)] for it in items}


def auc(pos: list[float], neg: list[float]) -> float:
    """Probability that a random error outranks a random correct item (ties count half)."""
    if not pos or not neg:
        return math.nan
    wins = sum(1.0 if p > q else 0.5 if p == q else 0.0 for p in pos for q in neg)
    return wins / (len(pos) * len(neg))


def _fold(w: str) -> str:
    """Accent- and case-folded, edge punctuation stripped (a correction's word may carry it)."""
    plain = "".join(c for c in unicodedata.normalize("NFD", w.lower()) if unicodedata.category(c) != "Mn")
    return plain.strip(".,;:!?¡¿\"'«»")


def _right_word(form: str, item: dict) -> bool:
    """Whether the flagged form is a word the instructor corrected."""
    return any(_fold(form) == _fold(c["from"]) for c in item["corrected"])


def report_concept(model: str, concept: str, items: list[dict], scores: dict[str, dict]) -> list[str]:
    rows = []
    for it in items:
        best = max(scores[_key(it)]["margins"], key=lambda m: m["margin"], default=None)
        rows.append(
            {
                "kind": it["kind"],
                "error": it["gold"] == "incorrect",
                "score": best["margin"] if best else -math.inf,
                "right_word": best is not None and _right_word(best["form"], it),
            }
        )
    errors = [r for r in rows if r["error"]]
    correct = [r for r in rows if not r["error"]]
    kept = [r for r in correct if r["kind"] == "kept"]
    lines = [
        f"### {concept} · `{model}`",
        "",
        f"{len(errors)} errors, {len(correct)} correct ({len(kept)} kept by the instructor, {len(correct) - len(kept)} changed but acceptable).",
        f"AUC errors vs all correct: **{auc([r['score'] for r in errors], [r['score'] for r in correct]):.3f}**; vs kept only: {auc([r['score'] for r in errors], [r['score'] for r in kept]):.3f} (0.5 = chance, 1.0 = perfect ranking).",
        "",
        "| Threshold (nats) | Flagged | Errors caught | False accusations (kept) | Precision | Right word |",
        "|---|---|---|---|---|---|",
    ]
    thresholds = sorted({r["score"] for r in rows if r["score"] > -math.inf}, reverse=True)
    best95 = best90 = None
    for t in thresholds:
        hits = [r for r in rows if r["score"] >= t]
        caught = [r for r in hits if r["error"]]
        precision = len(caught) / len(hits)
        if precision >= 0.95:
            best95 = (t, len(caught), len(hits) - len(caught))
        if precision >= 0.90:
            best90 = (t, len(caught), len(hits) - len(caught))
    # A readable table: thresholds where the errors caught reach each fifth of the errors.
    marks = {math.ceil(len(errors) * k / 5) for k in range(1, 6)} if errors else set()
    shown: set[int] = set()
    for t in thresholds:
        hits = [r for r in rows if r["score"] >= t]
        caught = [r for r in hits if r["error"]]
        if len(caught) in marks and len(caught) not in shown:
            shown.add(len(caught))
            false = [r for r in hits if not r["error"]]
            lines.append(
                f"| {t:.2f} | {len(hits)} | {len(caught)}/{len(errors)} | {len(false)} ({sum(r['kind'] == 'kept' for r in false)}) "
                f"| {len(caught) / len(hits):.2f} | {sum(r['right_word'] for r in caught)}/{len(caught)} |"
            )
    lines.append("")
    for label, b in (("precision ≥ 0.95", best95), ("precision ≥ 0.90", best90)):
        found = f"{b[1]}/{len(errors)} (threshold {b[0]:.2f}, {b[2]} false accusations)." if b else "none."
        lines.append(f"- Most errors caught at {label}: {found}")
    lines.append("")
    return lines


def _write_report(name: str, lines: list[str]) -> Path:
    out = REPO_ROOT / "reports" / "lmscore" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def score(
    language: str = "es", split: str = "dev", models: str = DEFAULT_MODELS, device: str = "auto", dtype: str = "auto"
) -> Path:
    file = pairs_file(language, split)
    items = read_jsonl(file)
    if not items:
        raise FileNotFoundError(f"No pairs in {file}: run `glotty lm pairs --split {split}` first")
    device = pick_device(device)
    specs = [m.strip() for m in models.split(",") if m.strip()]
    lines = [
        f"# Minimal-pair scoring: {file.stem}",
        "",
        f"Models: {', '.join(f'`{m}`' for m in specs)}. Margin = log P(variant) − log P(original), item score = largest margin.",
        "",
    ]
    for spec in specs:
        ref = parse_model(spec)
        scores = score_items(ref, items, file.parent / f"scores-{file.stem}-{ref.slug}.jsonl", device, dtype)
        for concept in sorted({it["concept"] for it in items}):
            lines += report_concept(spec, concept, [it for it in items if it["concept"] == concept], scores)
    return _write_report(f"{file.stem}.md", lines)


def apply_rule(language: str = "es", split: str = "dev") -> Path:
    """The frozen rule on cached scores: errors caught, false accusations and precision per concept."""
    file = pairs_file(language, split)
    items = read_jsonl(file)
    rules = RULES[language]
    refs = {ref for rule in rules.values() for ref in rule.models}
    scores = {}
    for ref in refs:
        cache = file.parent / f"scores-{file.stem}-{ref.slug}.jsonl"
        if not cache.exists():
            raise FileNotFoundError(
                f"missing {cache}: run `glotty lm score --split {split}` with {ref.kind}:{ref.name} first"
            )
        scores[ref] = {r["key"]: [m["margin"] for m in r["margins"]] for r in read_jsonl(cache)}

    lines = [f"# Frozen minimal-pair rule: {file.stem}", ""]
    for concept, rule in rules.items():
        rows = [it for it in items if it["concept"] == concept]
        if not rows:
            continue
        hits = []
        for it in rows:
            margins = {ref: scores[ref][_key(it)] for ref in rule.models}
            # A word is flagged when every model's margin for it reaches the threshold.
            agreed = [i for i in range(len(it["pairs"])) if flagged(rule, {ref: m[i] for ref, m in margins.items()})]
            if agreed:
                best = max(agreed, key=lambda i, margins=margins: min(m[i] for m in margins.values()))
                hits.append((it, it["pairs"][best], min(m[best] for m in margins.values())))
        errors = [it for it in rows if it["gold"] == "incorrect"]
        caught = [h for h in hits if h[0]["gold"] == "incorrect"]
        false = [h for h in hits if h[0]["gold"] != "incorrect"]
        right = sum(_right_word(p["form"], it) for it, p, _ in caught)
        precision = len(caught) / len(hits) if hits else math.nan
        names = [ref.slug for ref in rule.models]
        lines += [
            f"## {concept}",
            "",
            f"Rule: {' and '.join(names)}{' agree on the same word,' if len(names) > 1 else ''} margin ≥ {rule.threshold} nats.",
            "",
            f"- Errors caught: **{len(caught)}/{len(errors)}** (right word {right}/{len(caught)})",
            f"- False accusations: **{len(false)}** ({sum(it['kind'] == 'kept' for it, _, _ in false)} on forms the instructor kept)",
            f"- Precision: **{precision:.2f}** of {len(hits)} flagged; {len(rows) - len(errors)} correct items in all",
            "",
        ]
        for it, p, m in false:
            lines.append(
                f"  - False accusation [{it['kind']}], {p['form']} → {p['alternative']} (margin {m:.2f}): {it['text'][:200]}"
            )
        if false:
            lines.append("")
    return _write_report(f"{file.stem}-rule.md", lines)
