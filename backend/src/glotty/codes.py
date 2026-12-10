"""
Reference diagnosis codes from a governance judge: given a learner's text and
a settled correction, the judge names the contrast with a code from the
concept's approved taxonomy. The instructions are scripts/train-codes.ts's,
word for word, so codes written by either pipeline compare.
"""

import json

from pydantic import BaseModel, ConfigDict

from glotty.language import LanguagePack, concept_taxonomy
from glotty.taxonomy import render_codes


class JudgeCode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diagnosis_code: str
    error_span: str
    correction: str
    analysis: str


def code_instructions(pack: LanguagePack, concept: str) -> str:
    name = pack.concept(concept).name
    codes = render_codes(concept_taxonomy(pack, concept))
    return f"""You are an expert {pack.name} teacher and applied linguist. You will receive a short text written by a learner of {pack.name}, the task prompt, and the change a teacher made to a {name} choice. The change is settled: the learner's form is wrong. Your job is to say why, using the codes below. Each code names a meaning contrast the learner got wrong in this response; it is not a guess about the learner's general strategy.

Return:
- diagnosis_code: the one code that best names the contrast the learner got wrong here; NONE if none fits. Read each code's "Is NOT this code" examples before choosing.
- error_span: the learner's wrong word(s), copied exactly from the response.
- correction: the teacher's form(s).
- analysis: 1-2 sentences in English, as a teacher would explain it: the target form, the meaning the learner intended, and why that meaning needs the corrected form. Do not mention the teacher.

## Codes for {name}

{codes}"""


def code_input(prompt: str, response: str, changes: list[tuple[str, str]]) -> str:
    """The judge's input, as train-codes.ts sends it."""
    return json.dumps(
        {"prompt": prompt, "response": response, "instructor_changed": [f"{a} -> {b}" for a, b in changes]},
        ensure_ascii=False,
        separators=(",", ":"),
    )


async def train_codes(language: str = "es", corpus: str = "cowsl2h", concurrency: int = 4, check: int = 0) -> bool:
    """
    Codes every instructor-corrected error in the training pool (ported from
    scripts/train-codes.ts): appends to data/train/codes-<lang>-<taxonomy>.jsonl
    one line per item as it completes (resumable); NONE when no code fits.

    check > 0 re-codes a fixed sample (by hash) of that many coded items into
    codes-<lang>-<taxonomy>-check.jsonl and reports how often the codes match:
    run-to-run agreement when the judge is the one that coded them (there is
    one judge since Gemini was dropped). Returns False when a call failed.
    """
    import asyncio
    import hashlib
    from collections import Counter

    from glotty.config import settings
    from glotty.gold.store import append_jsonl, read_jsonl
    from glotty.governance import governance_config, governed_json
    from glotty.language import load_language
    from glotty.progress import progress

    config = governance_config()
    pack = load_language(language)
    valid = {s.key: {t.code for t in concept_taxonomy(pack, s.key)} for s in pack.concepts}
    folder = settings().data_dir / "train"
    out_file = folder / f"codes-{pack.code}-{pack.taxonomy}.jsonl"
    check_file = folder / f"codes-{pack.code}-{pack.taxonomy}-check.jsonl"
    target = check_file if check else out_file
    pool = [p for p in read_jsonl(folder / f"{corpus}-pool.jsonl") if p["language"] == pack.code]
    coded = read_jsonl(out_file)
    done = {c["id"] for c in read_jsonl(target)}

    def h(s: str) -> str:
        return hashlib.sha256(s.encode()).hexdigest()

    sample = None
    if check:
        others = sorted(coded, key=lambda c: h(c["id"]))
        sample = {c["id"] for c in others[:check]}
    todo = [p for p in pool if p["kind"] == "error" and p["id"] not in done and (sample is None or p["id"] in sample)]
    print(
        f"{'Re-coding' if sample is not None else 'Coding'} {len(todo)} errors with {config.ref} against taxonomy "
        f"{pack.taxonomy} ({len(done)} already done) into {target}."
    )
    bar = progress(len(todo), "coded")
    gate = asyncio.Semaphore(concurrency)
    failed = 0

    async def one(p: dict) -> None:
        nonlocal failed
        async with gate:
            try:
                result = await governed_json(
                    name="train_code",
                    schema=JudgeCode,
                    instructions=code_instructions(pack, p["concept"]),
                    input=code_input(p["prompt"], p["response"], [(f["from"], f["to"]) for f in p["findings"]]),
                    config=config,
                )
                data = result.data.model_dump()
                if data["diagnosis_code"] not in valid[p["concept"]]:
                    data["diagnosis_code"] = "NONE"
                row = {"id": p["id"], "concept": p["concept"], **data, "taxonomy": pack.taxonomy, "coder": config.ref}
                append_jsonl(target, [row])
                bar.tick()
            except Exception as err:  # noqa: BLE001 - reported per item, the run goes on
                failed += 1
                print(f"\n  {p['id']}: {str(err)[:200]}")
                bar.tick(False)

    await asyncio.gather(*(one(p) for p in todo))
    bar.done()
    total = len(read_jsonl(target))
    print(f"{total} coded in {target}" + (f"; {failed} failed, re-run to retry" if failed else "") + ".")
    if sample is not None:
        before = {c["id"]: c["diagnosis_code"] for c in coded}
        pairs = [(before[c["id"]], c["diagnosis_code"]) for c in read_jsonl(check_file) if c["id"] in sample]
        if pairs:
            n = len(pairs)
            same = sum(a == b for a, b in pairs)
            family = sum(a.split(".")[0] == b.split(".")[0] for a, b in pairs)
            print(
                f"Same code: {same}/{n} ({round(100 * same / n)}%). Same family: {family}/{n} ({round(100 * family / n)}%)."
            )
            diffs = Counter(f"{a} -> {b}" for a, b in pairs if a != b).most_common(8)
            if diffs:
                print("Most common differences (original -> re-coded): " + ", ".join(f"{k} ×{v}" for k, v in diffs))
    return not failed
