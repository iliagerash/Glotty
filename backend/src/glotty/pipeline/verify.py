"""
The preference filter (Workflow v2): instructors sometimes "correct" a form
that was already acceptable. The governance judge checks every
instructor-corrected error and says, per change, whether the learner's form is
a clear error, acceptable as written, or unclear. It can only remove error
labels, never add one. Ported from scripts/errors-verify.ts.

Verdicts are cached in data/verify/<language>.jsonl (append-only, resumable;
the last verdict for a key wins). Before applying, the run prints its
agreement with the Claude audit sample (data/verify/audit-*). Applying: an
item whose changes are all clear errors stays an error; all acceptable, it
becomes a correct example (the note keeps the instructor's change); unclear or
mixed, it is removed from the label set or pool (the gold item itself stays).
Applying is idempotent: a set or pool already filtered comes out unchanged.
"""

import asyncio
import json
import re
from collections import Counter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from glotty.config import settings
from glotty.gold.store import append_jsonl, read_items, read_jsonl, read_model_labels, write_jsonl, write_model_labels
from glotty.governance import governance_config, governed_json
from glotty.language import LanguagePack, load_language
from glotty.progress import progress

VERDICTS = ("clear_error", "acceptable", "unclear")

# Bump when the instructions change. v1 was too lenient on preterite/imperfect
# (Claude audit, data/verify/audit-claude.md): its "error" verdicts were
# reliable and are kept; everything else is judged again.
PROMPT_VERSION = 2

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["changes"],
    "properties": {
        "changes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["from", "to", "verdict", "reason"],
                "properties": {
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                    "verdict": {"type": "string", "enum": list(VERDICTS)},
                    "reason": {"type": "string"},
                },
            },
        }
    },
}


class ChangeVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_: str = Field(alias="from")
    to: str
    verdict: Literal["clear_error", "acceptable", "unclear"]
    reason: str


class Result(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changes: list[ChangeVerdict]


def instructions(language: str, concept: str, guidance: str | None = None) -> str:
    extra = f"\nFor {concept} specifically: {guidance}\n" if guidance else ""
    return f"""You are an experienced teacher of {language} as a foreign language. A learner wrote the response below to the prompt; an instructor then changed some {concept} choices. Instructors sometimes change a form that was already acceptable, as a matter of style or preference. For each change, judge only the {concept} choice, nothing else in the sentence:
- clear_error: on the most natural reading of the whole response and prompt, the learner's form is wrong; a careful native teacher would mark it.
- acceptable: a careful native teacher would leave the learner's form unmarked here. It is not enough that some reading can be constructed for it: if the context (frame words, the forms around it, the prompt) points to the instructor's form, the learner's form is a clear_error. If you would say the instructor's form "fits better", "is more natural" or "more clearly expresses" the meaning, that is a clear_error, not acceptable.
- unclear: the intended meaning is too unclear to decide, or the learner's form and the correction are both off.
{extra}
Return one entry per change, in the order given, with a one-sentence reason."""


def item_verdict(changes: list[dict]) -> str:
    if all(c["verdict"] == "clear_error" for c in changes):
        return "error"
    return "acceptable" if all(c["verdict"] == "acceptable" for c in changes) else "drop"


def changes_from_notes(notes: str | None) -> list[dict]:
    """ "instructor corrected: fue -> era; para -> por" -> changes."""
    notes = notes or ""
    if not notes.startswith("instructor corrected:"):
        return []
    pairs = [s.strip().split(" -> ") for s in notes[len("instructor corrected:") :].split(";")]
    return [{"from": p[0], "to": p[1]} for p in pairs if len(p) == 2]


def _concept_of(pack: LanguagePack, label_set: str) -> str:
    return re.sub(r"-dev$", "", re.sub(rf"^anchor-{pack.code}-", "", label_set))


def default_sets(pack: LanguagePack) -> list[str]:
    folder = settings().data_dir / "gold" / "model_labels"
    return sorted(f.stem for f in folder.glob(f"anchor-{pack.code}-*.jsonl"))


async def verify(
    language: str = "es",
    sets: list[str] | None = None,
    pool: str | None = None,
    concurrency: int = 4,
    apply: bool = True,
) -> bool:
    """Returns False when a call failed (nothing is applied then)."""
    pack = load_language(language)
    if sets is None and pool is None:
        # Default: every anchor set of the language, and the COWS-L2H training pool.
        sets, pool = default_sets(pack), "cowsl2h"
        print(f"Sets: {','.join(sets)}; pool: {pool}.")
    sets = sets or []
    config = governance_config()
    cache_file = settings().data_dir / "verify" / f"{pack.code}.jsonl"
    cache = {v["key"]: v for v in read_jsonl(cache_file)}

    def current(v: dict | None) -> bool:
        # Made with this prompt version, or an "error" from an earlier one (those were reliable).
        return bool(v) and (v.get("prompt_version", 1) == PROMPT_VERSION or v["verdict"] == "error")

    # Every corrected error to check, keyed by item and concept (an item can be in two concepts' sets).
    items = {i["id"]: i for i in read_items()}
    jobs: dict[str, dict] = {}
    for name in sets:
        concept = _concept_of(pack, name)
        for label in read_model_labels(name).values():
            ch = changes_from_notes(label.get("notes"))
            item = items.get(label["item_id"])
            if label["evaluation"] != "incorrect" or not ch or not item:
                continue
            key = f"{label['item_id']}|{concept}"
            jobs[key] = {
                "key": key,
                "concept": concept,
                "prompt": item["prompt"],
                "response": item["response"],
                "changes": ch,
            }
    pool_file = settings().data_dir / "train" / f"{pool}-pool.jsonl" if pool else None
    pool_rows = read_jsonl(pool_file) if pool_file else []
    for p in pool_rows:
        if p["kind"] == "error":
            key = f"{p['id']}|{p['concept']}"
            changes = [{"from": f["from"], "to": f["to"]} for f in p["findings"]]
            jobs[key] = {
                "key": key,
                "concept": p["concept"],
                "prompt": p["prompt"],
                "response": p["response"],
                "changes": changes,
            }

    todo = [j for j in jobs.values() if not current(cache.get(j["key"]))]
    print(
        f"{len(jobs)} corrected errors to verify ({len(jobs) - len(todo)} already current) with {config.ref}, prompt v{PROMPT_VERSION}."
    )
    bar = progress(len(todo), "verified")
    gate = asyncio.Semaphore(concurrency)
    failed = 0

    async def one(job: dict) -> None:
        nonlocal failed
        spec = pack.concept(job["concept"])
        async with gate:
            try:
                result = await governed_json(
                    name="verify_correction",
                    schema=Result,
                    json_schema=SCHEMA,
                    instructions=instructions(pack.name, spec.name, spec.verify_guidance),
                    input=json.dumps(
                        {"prompt": job["prompt"], "response": job["response"], "changes": job["changes"]},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    config=config,
                )
                changes = [c.model_dump(by_alias=True) for c in result.data.changes]
                if len(changes) != len(job["changes"]):
                    raise ValueError(f"expected {len(job['changes'])} verdicts, got {len(changes)}")
                v = {
                    "key": job["key"],
                    "changes": changes,
                    "verdict": item_verdict(changes),
                    "verifier": config.ref,
                    "prompt_version": PROMPT_VERSION,
                }
                append_jsonl(cache_file, [v])
                cache[job["key"]] = v
                bar.tick()
            except Exception as err:  # noqa: BLE001 - reported per item; nothing is applied after a failure
                failed += 1
                print(f"\n  {job['key']}: {str(err)[:200]}")
                bar.tick(False)

    await asyncio.gather(*(one(j) for j in todo))
    bar.done()
    if failed:
        print(f"{failed} failed; nothing applied. Re-run to retry them.")
        return False
    audit_agreement(cache)
    if not apply:
        print("--no-apply: verdicts cached, label sets and pool unchanged.")
        return True
    for name in sets:
        apply_to_set(pack, name, cache)
    if pool_file:
        apply_to_pool(pool_file, pool_rows, cache)
    return True


def _note(v: dict) -> str:
    return "; ".join(f"{c['from']} -> {c['to']}: {c['verdict']}" for c in v["changes"])


def apply_to_set(pack: LanguagePack, name: str, cache: dict[str, dict]) -> None:
    concept = _concept_of(pack, name)
    tally: Counter[str] = Counter()
    out = []
    for label in read_model_labels(name).values():
        v = cache.get(f"{label['item_id']}|{concept}")
        if label["evaluation"] != "incorrect" or not v or not changes_from_notes(label.get("notes")):
            out.append(label)
            continue
        tally[v["verdict"]] += 1
        if v["verdict"] == "error":
            stamp = f"Verified as a clear error by {v['verifier']}."
            rationale = label.get("rationale") or ""
            out.append(label if stamp in rationale else {**label, "rationale": f"{rationale} {stamp}".strip()})
        elif v["verdict"] == "acceptable":
            changed = label["notes"][len("instructor corrected: ") :]
            out.append(
                {
                    **label,
                    "evaluation": "correct",
                    "notes": f"instructor changed {changed}, but the learner's form is acceptable ({v['verifier']})",
                    "rationale": _note(v),
                }
            )
    write_model_labels(name, out)  # type: ignore[arg-type]
    print(
        f"{name}: {tally['error']} errors kept, {tally['acceptable']} now correct (acceptable as written), "
        f"{tally['drop']} removed (unclear or mixed). {len(out)} labels."
    )


def apply_to_pool(pool_file, pool_rows: list[dict], cache: dict[str, dict]) -> None:
    tally: Counter[str] = Counter()
    out = []
    for p in pool_rows:
        v = cache.get(f"{p['id']}|{p['concept']}") if p["kind"] == "error" else None
        if not v:
            out.append(p)
            continue
        tally[v["verdict"]] += 1
        if v["verdict"] == "error":
            out.append(p)
        elif v["verdict"] == "acceptable":
            out.append(
                {
                    **p,
                    "kind": "correct",
                    "findings": [],
                    "untouched": p["untouched"] + [f["from"] for f in p["findings"]],
                }
            )
    write_jsonl(pool_file, out)
    print(
        f"pool: {tally['error']} errors kept, {tally['acceptable']} now correct, {tally['drop']} removed. {len(out)} items."
    )


def audit_agreement(cache: dict[str, dict]) -> None:
    """Agreement with the Claude audit (data/verify/audit-*.json): the auditor's blind item verdicts on a fixed sample."""
    folder = settings().data_dir / "verify"
    sample_file, claude_file = folder / "audit-sample.json", folder / "audit-claude-verdicts.json"
    if not sample_file.exists() or not claude_file.exists():
        return
    sample = json.loads(sample_file.read_text(encoding="utf-8"))
    claude = {c["n"]: c["per_change"] for c in json.loads(claude_file.read_text(encoding="utf-8"))}
    for concept in dict.fromkeys(s["concept"] for s in sample):
        rows = [s for s in sample if s["concept"] == concept and s["key"] in cache and s["n"] in claude]
        table = Counter(f"{cache[s['key']]['verdict']} / {item_verdict(claude[s['n']])}" for s in rows)
        agree = sum(cache[s["key"]]["verdict"] == item_verdict(claude[s["n"]]) for s in rows)
        pairs = ", ".join(f"{k} {v}" for k, v in table.items())
        print(f"Audit sample, {concept}: agreement {agree}/{len(rows)}; current / auditor: {pairs}")
