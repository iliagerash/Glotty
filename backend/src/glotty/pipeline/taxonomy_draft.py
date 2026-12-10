"""
Step 2 of Workflow v2: drafts a concept's taxonomy (v2) bottom-up from real
learner errors, with the governance judge. Ported from
scripts/taxonomy-draft.ts.

For each concept, the judge gets real instructor-corrected errors from the
training pool (never the anchor sets), the v1 codes for that concept and the
v1 taxonomy review where they exist, and returns contrast codes in the
taxonomy format plus the code it gives each sample error, so coverage and
frequency are visible. With a review file, it is a revision: the drafter also
gets its previous draft and the review, and the previous draft is kept as
draft-v2-<concept>-<model>.prev.json. Writes
data/taxonomy/<language>/draft-v2-<concept>-<model>.json and .md. Nothing is
approved here: approving is copying a draft to <taxonomy>-<concept>.json.
"""

import hashlib
import json
import re
import shutil
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from glotty.config import REPO_ROOT, settings
from glotty.gold.store import read_jsonl
from glotty.governance import governance_config, governed_json
from glotty.language import load_language
from glotty.pipeline.anchors import now_iso
from glotty.progress import waiting


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DraftCode(_Strict):
    code: str
    name: str
    definition: str
    positive_examples: list[str]
    negative_examples: list[str]
    distinguishing_probe: str
    intervention_family: str


class Assignment(_Strict):
    i: int
    code: str
    why: str


class Draft(_Strict):
    summary: str
    codes: list[DraftCode]
    assignments: list[Assignment]
    left_out: str


REVISION = """

This is a revision round. You also get your previous draft (previous_draft) and an independent review of it by another expert (review), which may cover several concepts: use the parts about this concept. Address every point the review makes about this concept: apply it, or keep your version and say why in the summary. The error sample may have changed since the previous draft (duplicates removed, corrections an expert judged acceptable removed), so assign every error again."""


def instructions(language: str, concept: str, prefix: str, has_v1: bool) -> str:
    reference = (
        "\n\nThe v1 codes and an independent review of them are given for reference. Do not copy them; keep what the evidence supports and fix what the review found."
        if has_v1
        else "\n\nThere are no earlier codes for this concept."
    )
    return f"""You are an expert in second language acquisition of {language} and in designing diagnostic error taxonomies for language tutoring. Design version 2 of the taxonomy for one concept, "{concept}", bottom up from the real learner errors you are given.

How the codes are used: an evaluator reads one short response from a learner, decides whether the {concept} choices are right, and for an error gives ONE code. The code is a contrast: which meaning distinction the learner got wrong in this response. Patterns that only show across many responses (L1 transfer, no system at all, avoidance) are NOT codes: a separate learner model infers them from a learner's history of contrasts. When no code fits, the evaluator abstains; that is not a code either.

Each code must:
- name one meaning contrast a Spanish teacher would recognise and teach (for example "a habit told as a single completed event"), covering errors in either direction only if both directions call for the same practice;
- be assignable from the response and its prompt alone, and be distinguishable from every other code;
- lead to practice different from the other codes (intervention_family);
- be supported by the errors given: do not add a code no error shows unless it is a standard, frequent contrast for learners at this level, and say so in its definition.

The errors come from instructor corrections of learner essays (all levels, mostly English speakers). Some corrections are a teacher's preference rather than a clear error; do not build a code on those. Each error has an index i, the task prompt, the response (two sentences), and the instructor's change(s) to the target form.

Return:
- codes: {prefix}.01, {prefix}.02, ... in a sensible order. Keep the set small (usually 5-8). For each: a short name; a definition that says when to use it AND when not to; 2-4 positive_examples (learner sentences with the error and the correction in brackets, e.g. "Cuando fui niño [era], ..."), preferably adapted from the errors given; 2-3 negative_examples (correct look-alikes that are NOT this error, with why); a distinguishing_probe (a short exercise that separates it from its nearest neighbour code); an intervention_family (snake_case name of the practice it leads to).
- assignments: for EVERY error index, the code you give it, or "NONE" when no code fits (it is not a {concept} error, the correction is a preference, or the meaning is unclear), with a few words why.
- summary: how the codes partition the errors, and how they differ from the v1 codes.
- left_out: patterns you saw but did not make codes, and why.{reference}"""


async def draft(
    language: str = "es",
    concept: str | None = None,
    corpus: str = "cowsl2h",
    sample_size: int = 200,
    review: Path | None = None,
) -> None:
    config = governance_config()
    pack = load_language(language)
    pool = read_jsonl(settings().data_dir / "train" / f"{corpus}-pool.jsonl")
    review_file = settings().data_dir / "taxonomy" / "review-gpt-6-luna.json"
    v1_review = json.loads(review_file.read_text(encoding="utf-8")) if review_file.exists() else None
    out_dir = settings().data_dir / "taxonomy" / pack.code
    v1_file = settings().data_dir / "taxonomy" / "mvp_taxonomy.json"
    v1_all = json.loads(v1_file.read_text(encoding="utf-8")) if v1_file.exists() else []
    out_dir.mkdir(parents=True, exist_ok=True)

    for spec in [c for c in pack.concepts if not concept or c.key == concept]:
        errors = sorted(
            (p for p in pool if p["language"] == pack.code and p["concept"] == spec.key and p["kind"] == "error"),
            key=lambda p: hashlib.sha256(p["id"].encode()).hexdigest(),
        )[:sample_size]
        sample = [
            {
                "i": i,
                "prompt": p["prompt"],
                "response": p["response"],
                "instructor_changed": [f"{f['from']} -> {f['to']}" for f in p["findings"]],
                "level": p["level"],
                "l1": p["l1"],
            }
            for i, p in enumerate(errors)
        ]
        v1 = [t for t in v1_all if t["domain"] == spec.cluster]
        name = re.sub(r"[^a-z0-9.-]+", "-", config.model.lower())
        base = out_dir / f"draft-v2-{spec.key}-{name}"
        revision = None
        if review:
            revision = {
                "previous": json.loads(Path(f"{base}.json").read_text(encoding="utf-8")),
                "review": review.read_text(encoding="utf-8"),
            }
            shutil.copyfile(Path(f"{base}.json"), base.parent / f"{base.name}.prev.json")
        v1_codes = {t["code"] for t in v1}
        reviewed = [c for c in (v1_review or {}).get("codes", []) if c["code"] in v1_codes]
        print(f"{spec.key}: {len(sample)} real errors, {len(v1)} v1 codes, sending to {config.ref}.")

        payload = {
            "errors": sample,
            "v1_codes": v1,
            "v1_review": {"overall": (v1_review or {}).get("overall"), "codes": reviewed},
        }
        if revision:
            prev = revision["previous"]
            payload["previous_draft"] = {
                "summary": prev["summary"],
                "codes": prev["taxonomy"],
                "left_out": prev["left_out"],
            }
            payload["review"] = revision["review"]
        with waiting(f"{spec.key} draft"):
            result = await governed_json(
                name="taxonomy_draft",
                schema=Draft,
                instructions=instructions(pack.name, spec.name, spec.code_prefix, bool(v1))
                + (REVISION if revision else ""),
                input=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                config=config,
            )
        data = result.data

        counts = Counter(a.code for a in data.assignments)
        unassigned = len(sample) - len({a.i for a in data.assignments})
        taxonomy = [{**c.model_dump(), "domain": spec.cluster} for c in data.codes]
        record = {
            "drafted_by": config.ref,
            "drafted_at": now_iso(),
            "concept": spec.key,
            "summary": data.summary,
            "left_out": data.left_out,
            "taxonomy": taxonomy,
            "assignments": [a.model_dump() for a in data.assignments],
            "sample": sample,
        }
        Path(f"{base}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        def examples(code: str, n: int = 3, data=data, sample=sample) -> list[str]:
            picked = [a for a in data.assignments if a.code == code][:n]
            return [
                f"  - {sample[a.i]['response']} *({'; '.join(sample[a.i]['instructor_changed'])})* — {a.why}"
                for a in picked
                if 0 <= a.i < len(sample)
            ]

        revised = (
            f", revised against the review in `{_rel(review)}` (previous draft: `{base.name}.prev.json`)"
            if review
            else ""
        )
        md = [
            f"# Taxonomy v2 draft: {spec.name} ({spec.cluster})",
            "",
            f"Drafted {datetime.now(UTC).date().isoformat()} by {config.ref} with `glotty taxonomy draft` from {len(sample)} real instructor-corrected errors (training pool){revised}. Not approved.",
            "",
            "## Summary",
            "",
            data.summary,
            "",
            "## Coverage of the sample",
            "",
            "| Code | Name | Errors |",
            "| --- | --- | --- |",
            *[f"| {c.code} | {c.name} | {counts[c.code]} |" for c in data.codes],
            f"| NONE | no code fits | {counts['NONE']} |",
            *(["", f"{unassigned} sample errors got no assignment at all."] if unassigned else []),
            "",
            "## Codes",
            "",
        ]
        for c in data.codes:
            md += [
                f"### {c.code}: {c.name}",
                "",
                c.definition,
                "",
                f"**Is this code:** {' | '.join(c.positive_examples)}",
                "",
                f"**Is not this code:** {' | '.join(c.negative_examples)}",
                "",
                f"**Probe:** {c.distinguishing_probe}",
                "",
                f"**Practice:** `{c.intervention_family}`",
                "",
                "Sample errors given this code:",
                *examples(c.code),
                "",
            ]
        md += ["## No code (NONE)", "", *examples("NONE", 12), "", "## Left out", "", data.left_out, ""]
        Path(f"{base}.md").write_text("\n".join(md), encoding="utf-8")
        print(f"  {len(data.codes)} codes; NONE {counts['NONE']}; wrote {base}.md and .json")


def _rel(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(p)
