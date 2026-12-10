"""
Explainer benchmark: which model should explain a decided error. Real model
calls; nothing offline.

Items are settled errors with one correction each, never held-out:
the dev anchor errors (anchor-<lang>-<concept>-dev) and a fixed sample of the
training pool's errors (data/train/<corpus>-pool.jsonl), per concept.

- Reference codes: the governance judge codes every item (cached in
  data/explain/codes-<lang>-<judge>.jsonl, resumable). One judge, so code
  agreement is provisional.
- Candidates explain every item through the gateway (glotty.explain).
- The judge also reads each explanation blind (no model name) and calls it
  good, flawed or wrong.

Writes reports/explain-bench/<run>/: one JSONL per model and report.md.
"""

import asyncio
import hashlib
import json
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict

from glotty.ai.config import resolve_model
from glotty.codes import JudgeCode, code_input, code_instructions
from glotty.config import REPO_ROOT, settings
from glotty.explain import ErrorToExplain, corrected_response, explain
from glotty.gold.metrics import percentile
from glotty.gold.store import append_jsonl, read_items, read_jsonl, read_model_labels, write_jsonl
from glotty.governance import GovernanceConfig, governance_config, governed_json
from glotty.language import LanguagePack, concept_taxonomy, load_language
from glotty.progress import progress

DEFAULT_MODELS = [
    "cloudflare:@cf/moonshotai/kimi-k2.6#none",
    "cloudflare:@cf/openai/gpt-oss-120b#low",
]
# Left out: glm-5.3#low (the smoke run, 2026-10-23: reasoning used all 4,096 tokens on one item, 2m21s);
# deepseek-v4-flash#low (2026-10-23: rate-limited by Workers AI on 64 of 140 items, and kept failing after that).


class Grade(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["good", "flawed", "wrong"]
    problem: str


def grade_instructions(pack: LanguagePack, concept: str) -> str:
    name = pack.concept(concept).name.lower()
    return f"""You review a teacher's explanation, written for an adult learner of {pack.name}, of one error in the learner's text. The error is settled: the learner wrote the learner_form where the correct_form is needed. Judge only the explanation, not the correction and not the learner.

The explanation is meant to cover only the {name} choice. Leaving out other errors in the same words or text (person, agreement, spelling, vocabulary) is correct, not a flaw.

Return:
- verdict: "good" if the explanation gives a reason that is true of this sentence and explains why the correct form is needed, and nothing in it is false; "flawed" if the reason is right but part of it is misleading, vague or off the point; "wrong" if the reason is false for this sentence, it argues for the learner's form, or it explains a different word.
- problem: one sentence on what is wrong, or "" if the verdict is good."""


def _first_change(notes: str) -> tuple[str, str] | None:
    m = re.search(r"(\S+) -> (\S+?)(?:;|,|$)", notes)
    return (m.group(1), m.group(2)) if m else None


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def bench_items(pack: LanguagePack, per_concept: int, corpus: str = "cowsl2h") -> list[dict]:
    """
    Dev anchor errors, then the pool sample, per concept; each with its first
    correction. Items where the wrong form occurs more than once are left out:
    the corrections don't say which occurrence was changed.
    """
    items = {i["id"]: i for i in read_items()}
    pool = [
        p
        for p in read_jsonl(settings().data_dir / "train" / f"{corpus}-pool.jsonl")
        if p["kind"] == "error" and p["language"] == pack.code and p["findings"]
    ]
    rows = []
    for spec in pack.concepts:
        for label in read_model_labels(f"anchor-{pack.code}-{spec.key}-dev").values():
            item = items.get(label["item_id"])
            change = _first_change(label.get("notes") or "")
            if label["evaluation"] != "incorrect" or not item or not change:
                continue
            rows.append(_row("anchor-dev", spec.key, item["id"], item["prompt"], item["response"], *change))
        sample = sorted((p for p in pool if p["concept"] == spec.key), key=lambda p: _hash(p["id"]))[:per_concept]
        for p in sample:
            f = p["findings"][0]
            rows.append(_row("pool", spec.key, p["id"], p["prompt"], p["response"], f["from"], f["to"]))
    return [r for r in rows if len(re.findall(rf"(?<!\w){re.escape(r['form'])}(?!\w)", r["response"])) == 1]


def _row(source, concept, item_id, prompt, response, form, correction) -> dict:
    return {
        "key": f"{source}:{item_id}:{concept}",
        "source": source,
        "concept": concept,
        "item_id": item_id,
        "prompt": prompt,
        "response": response,
        "form": form,
        "correction": correction,
    }


async def _run_all(label: str, todo: list, work: Callable[[object], Awaitable[None]], concurrency: int) -> int:
    """Runs work on every item with a progress line; returns the number that failed."""
    bar = progress(len(todo), label)
    gate = asyncio.Semaphore(concurrency)
    failed = 0

    async def one(x) -> None:
        nonlocal failed
        async with gate:
            try:
                await work(x)
                bar.tick()
            except Exception as err:  # noqa: BLE001 - reported per item, the run goes on
                failed += 1
                print(f"\n  {label}: {str(err)[:200]}")
                bar.tick(False)

    await asyncio.gather(*(one(x) for x in todo))
    bar.done()
    return failed


def _slug(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9.-]+", "_", s)


async def reference_codes(pack: LanguagePack, rows: list[dict], judge: GovernanceConfig, concurrency: int) -> dict:
    file = settings().data_dir / "explain" / f"codes-{pack.code}-{_slug(judge.ref)}.jsonl"
    file.parent.mkdir(parents=True, exist_ok=True)
    done = {r["key"]: r for r in (read_jsonl(file) if file.exists() else [])}
    valid = {s.key: {t.code for t in concept_taxonomy(pack, s.key)} for s in pack.concepts}

    async def code(row: dict) -> None:
        result = await governed_json(
            name="train_code",
            schema=JudgeCode,
            instructions=code_instructions(pack, row["concept"]),
            input=code_input(row["prompt"], row["response"], [(row["form"], row["correction"])]),
            config=judge,
        )
        c = result.data.diagnosis_code
        out = {"key": row["key"], "diagnosis_code": c if c in valid[row["concept"]] else "NONE", "coder": judge.ref}
        append_jsonl(file, [out])
        done[row["key"]] = out

    todo = [r for r in rows if r["key"] not in done]
    if todo:
        await _run_all(f"reference codes, {judge.ref}", todo, code, concurrency)
    return {k: v["diagnosis_code"] for k, v in done.items()}


async def run(
    language: str = "es",
    models: list[str] | None = None,
    per_concept: int = 40,
    grade: bool = True,
    concurrency: int = 4,
    limit: int | None = None,
) -> Path:
    pack = load_language(language)
    models = [resolve_model(m).ref for m in (models or DEFAULT_MODELS)]
    rows = bench_items(pack, per_concept)[:limit] if limit else bench_items(pack, per_concept)
    print(f"Explainer bench: {len(rows)} settled errors ({Counter(r['source'] for r in rows)}), {len(models)} models.")

    judge = governance_config()
    refs = await reference_codes(pack, rows, judge, concurrency)
    grade_with = judge if grade else None

    run_id = f"{datetime.now(UTC).strftime('%Y-%m-%dT%H-%M-%S')}-{language}"
    out_dir = REPO_ROOT / "reports" / "explain-bench" / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, dict[str, dict]] = {}
    by_key = {r["key"]: r for r in rows}

    async with httpx.AsyncClient(timeout=180) as client:
        for model in models:
            got: dict[str, dict] = {}

            async def one(row: dict, model=model, got=got) -> None:
                try:
                    e = await explain(
                        ErrorToExplain(
                            language, row["concept"], row["prompt"], row["response"], row["form"], row["correction"]
                        ),
                        model,
                        client=client,
                    )
                except Exception as err:
                    got[row["key"]] = {"key": row["key"], "error": f"{type(err).__name__}: {err}"[:500]}
                    raise
                got[row["key"]] = {
                    "key": row["key"],
                    "explanation": e.explanation,
                    "diagnosis_code": e.diagnosis_code,
                    "diagnosis_confidence": e.diagnosis_confidence,
                    "adjustment": e.adjustment,
                    "version": e.version,
                    "latency_ms": e.latency_ms,
                    "tokens_in": e.usage.input_tokens,
                    "tokens_out": e.usage.output_tokens,
                }

            await _run_all(model, rows, one, concurrency)

            if grade_with:

                async def grade(rec: dict) -> None:
                    row = by_key[rec["key"]]
                    g = await governed_json(
                        name="explanation_grade",
                        schema=Grade,
                        instructions=grade_instructions(pack, row["concept"]),
                        input=_grade_input(row, rec["explanation"]),
                        config=grade_with,
                    )
                    rec["grade"], rec["problem"] = g.data.verdict, g.data.problem

                await _run_all(f"grading {model}", [r for r in got.values() if "explanation" in r], grade, concurrency)

            write_jsonl(out_dir / f"{_slug(model)}.jsonl", [got[r["key"]] for r in rows if r["key"] in got])
            results[model] = got

    report = render_report(run_id, pack, rows, refs, judge.ref, results, grade)
    (out_dir / "report.md").write_text(report, encoding="utf-8")
    return out_dir / "report.md"


def _grade_input(row: dict, explanation: str) -> str:
    return json.dumps(
        {
            "response": row["response"],
            "learner_form": row["form"],
            "correct_form": row["correction"],
            "corrected_response": corrected_response(row["response"], row["form"], row["correction"]),
            "explanation": explanation,
        },
        ensure_ascii=False,
    )


def _pct(k: int, n: int) -> str:
    return f"{k}/{n} ({round(100 * k / n)}%)" if n else "n/a"


def render_report(run_id, pack, rows, refs, judge, results, graded) -> str:
    keys = [r["key"] for r in rows]
    ref = {k: refs[k] for k in keys if k in refs}
    out = [
        f"# Explainer benchmark {run_id}",
        "",
        f"{len(rows)} settled errors with one correction each ({', '.join(f'{s} {n}' for s, n in Counter(r['source'] for r in rows).items())}); no held-out items.",
        "",
        f"Reference codes from `{judge}` ({len(ref)} items, {sum(c == 'NONE' for c in ref.values())} NONE): one judge, so code agreement is provisional.",
        "",
        f"Explanations graded blind by `{judge}`." if graded else "Explanations not graded.",
        "",
        "| Model | Failed | Code = reference | No code | Good | Flawed | Wrong | p50 / p95 s | Tokens in / out |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    details = []
    for model, got in results.items():
        ok = [got[k] for k in keys if k in got and "explanation" in got[k]]
        failed = len(keys) - len(ok)
        code = lambda r: r["diagnosis_code"] or "NONE"  # noqa: E731
        ref_hit = sum(code(r) == ref[r["key"]] for r in ok if r["key"] in ref)
        ref_n = sum(r["key"] in ref for r in ok)
        grades = Counter(r.get("grade") for r in ok if r.get("grade"))
        graded = sum(grades.values())
        lat = [r["latency_ms"] / 1000 for r in ok]
        avg = lambda xs: round(sum(xs) / len(xs)) if xs else 0  # noqa: E731
        p50, p95 = percentile(lat, 50), percentile(lat, 95)
        out.append(
            f"| `{model}` | {failed} | {_pct(ref_hit, ref_n)} | {sum(not r['diagnosis_code'] for r in ok)} "
            f"| {_pct(grades['good'], graded)} | {_pct(grades['flawed'], graded)} | {_pct(grades['wrong'], graded)} "
            f"| {p50:.1f} / {p95:.1f} | {avg([r['tokens_in'] or 0 for r in ok])} / {avg([r['tokens_out'] or 0 for r in ok])} |"
            if lat
            else f"| `{model}` | {failed} | | | | | | | | |"
        )
        details += [f"## `{model}`", ""]
        for spec in pack.concepts:
            mine = [r for r in ok if r["key"].endswith(f":{spec.key}") and r["key"] in ref]
            details.append(
                f"- {spec.key}: code = reference {_pct(sum(code(r) == ref[r['key']] for r in mine), len(mine))}"
            )
        by_key = {r["key"]: r for r in rows}
        bad = [r for r in ok if r.get("grade") == "wrong"]
        if bad:
            details += [
                "",
                "<details><summary>Explanations graded wrong</summary>",
                "",
                "| Item | Change | Explanation | Grader |",
                "|---|---|---|---|",
            ]
            cell = lambda s: s.replace("|", "\\|").replace("\n", " ")  # noqa: E731
            for r in bad:
                row = by_key[r["key"]]
                details.append(
                    f"| {r['key']} | {row['form']} → {row['correction']} | {cell(r['explanation'])} | {cell(r['problem'])} |"
                )
            details += ["", "</details>"]
        errors = [got[k]["error"] for k in keys if k in got and "error" in got[k]]
        if errors:
            details += ["", f"Failures ({len(errors)}), first: `{errors[0][:200]}`"]
        details.append("")
    return "\n".join([*out, "", *details])
