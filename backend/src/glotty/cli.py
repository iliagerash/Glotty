"""
The pipeline CLI (`glotty …`), ported from the TypeScript scripts (phase 5).
Adding a concept (step 6) runs, in order: corpus prep (once per corpus),
anchors import (dev and held-out), pool export, errors verify, taxonomy draft
(then approve by hand), codes train, lm pairs / score on dev, freeze the rule
in glotty.detect.rule, then lm rule on held-out once.
"""

import asyncio
from pathlib import Path

import typer

from glotty import __version__
from glotty.config import settings

app = typer.Typer(help="Glotty pipeline and maintenance commands.", no_args_is_help=True)


@app.command()
def info() -> None:
    """Show the version and where data and prompts are read from."""
    s = settings()
    typer.echo(f"glotty {__version__}")
    typer.echo(f"data:     {s.data_dir}")
    typer.echo(f"prompts:  {s.prompts_dir}")
    typer.echo(f"database: {'configured' if s.database_url else 'not configured'}")


detector = typer.Typer(help="The native-LM error detector.", no_args_is_help=True)
app.add_typer(detector, name="detector")


@detector.command("check")
def detector_check(
    split: str = typer.Option("dev", help="dev or heldout anchors."),
    device: str = typer.Option("cpu", help="cpu (as the rule was measured), mps or cuda."),
    dtype: str = typer.Option("float32", help="float32 reproduces the measured scores; float16 is faster on a GPU."),
) -> None:
    """Reproduce the measured detector on the anchors: same pairs, same margins, same flags."""
    from glotty.detect.check import check, report

    result = check(split, device=device, dtype=dtype)
    typer.echo(report(result, split))
    raise typer.Exit(0 if result.ok else 1)


@detector.command("speed")
def detector_speed(
    n: int = typer.Option(20, help="Dev anchor responses to time."),
    device: str = typer.Option("cpu"),
) -> None:
    """Seconds per response, all concepts, with and without batching BETO across texts."""
    from glotty.detect.check import speed

    for label, seconds in speed(n, device=device).items():
        typer.echo(f"{label}: {seconds:.2f} s per response")


explainer = typer.Typer(help="The LLM that explains and codes a detected error.", no_args_is_help=True)
app.add_typer(explainer, name="explain")


@explainer.command("bench")
def explain_bench(
    models: str = typer.Option(
        "", help="Comma-separated model refs or tiers. Default: the candidates in glotty.explain_bench."
    ),
    per_concept: int = typer.Option(40, help="Training-pool errors per concept, on top of the dev anchor errors."),
    grade: bool = typer.Option(True, help="Have the judge grade every explanation."),
    concurrency: int = typer.Option(4),
    limit: int = typer.Option(0, help="Only the first N items (a smoke test)."),
    language: str = typer.Option("es"),
) -> None:
    """Which model should explain a decided error: codes against the judge, explanations graded blind."""
    from glotty.explain_bench import run

    report = asyncio.run(
        run(
            language,
            [m.strip() for m in models.split(",") if m.strip()] or None,
            per_concept,
            grade,
            concurrency,
            limit or None,
        )
    )
    typer.echo(report.read_text(encoding="utf-8").split("\n## ")[0])
    typer.echo(f"Report: {report}")


def _done(ok: bool) -> None:
    raise typer.Exit(0 if ok else 1)


corpus_app = typer.Typer(help="Learner corpora with native corrections.", no_args_is_help=True)
app.add_typer(corpus_app, name="corpus")


@corpus_app.command("prep")
def corpus_prep(
    source: Path = typer.Option(..., help="The corpus source, e.g. a clone of ucdaviscl/cowsl2h."),
    corpus: str = typer.Option("cowsl2h"),
) -> None:
    """Build the corpus's input and spaCy annotation files under data/morph (resumable)."""
    from glotty.corpora import corpus as get_corpus
    from glotty.language import load_language

    c = get_corpus(corpus)
    c.prepare(source, load_language(c.language).spacy_model)


anchors_app = typer.Typer(help="Anchor sets: learner sentences labelled by native corrections.", no_args_is_help=True)
app.add_typer(anchors_app, name="anchors")


@anchors_app.command("import")
def anchors_import(
    concept: str = typer.Option(..., help="The concept's key in the language pack."),
    split: str = typer.Option("heldout", help="heldout or dev students."),
    corpus: str = typer.Option("cowsl2h"),
    l1: str = typer.Option("en", help="Only students with this first language."),
    level: str = typer.Option("B1"),
    per_kind: int = typer.Option(40, help="Errors to sample; as many correct items follow."),
    dry_run: bool = typer.Option(False, help="Print the sample, write nothing."),
) -> None:
    """Sample a concept's anchor set from a corpus into data/gold."""
    from glotty.pipeline.anchors import import_anchors

    import_anchors(concept, split, corpus, l1, level, per_kind, dry_run)


pool_app = typer.Typer(help="The training pool of corrected learner errors.", no_args_is_help=True)
app.add_typer(pool_app, name="pool")


@pool_app.command("export")
def pool_export(
    corpus: str = typer.Option("cowsl2h"),
    correct: int = typer.Option(450, help="Correct items kept per concept."),
) -> None:
    """Write data/train/<corpus>-pool.jsonl from training students' essays."""
    from glotty.pipeline.pool import export_pool

    export_pool(corpus, correct)


errors_app = typer.Typer(help="The preference filter on instructor corrections.", no_args_is_help=True)
app.add_typer(errors_app, name="errors")


@errors_app.command("verify")
def errors_verify(
    sets: str = typer.Option(
        "", help="Comma-separated anchor label sets. Default (with no --pool): all of the language's."
    ),
    pool: str = typer.Option("", help="A corpus whose training pool to filter. Default (with no --sets): cowsl2h."),
    language: str = typer.Option("es"),
    concurrency: int = typer.Option(4),
    apply: bool = typer.Option(True, help="--no-apply caches verdicts and leaves the sets and pool unchanged."),
) -> None:
    """Have the judge check every corrected error; drop or relabel corrections that were preferences."""
    from glotty.pipeline.verify import verify

    names = [s.strip() for s in sets.split(",") if s.strip()]
    both_unset = not names and not pool
    _done(
        asyncio.run(
            verify(language, None if both_unset else names, None if both_unset else pool or None, concurrency, apply)
        )
    )


taxonomy_app = typer.Typer(help="Diagnosis-code taxonomies.", no_args_is_help=True)
app.add_typer(taxonomy_app, name="taxonomy")


@taxonomy_app.command("draft")
def taxonomy_draft(
    language: str = typer.Option("es"),
    concept: str = typer.Option("", help="One concept; default: every concept of the language."),
    corpus: str = typer.Option("cowsl2h"),
    sample: int = typer.Option(200, help="Pool errors given to the drafter."),
    review: Path | None = typer.Option(None, help="A review file: revise the existing draft against it."),
) -> None:
    """Draft a concept's codes bottom-up from real errors (one judge call per concept)."""
    from glotty.pipeline.taxonomy_draft import draft

    asyncio.run(draft(language, concept or None, corpus, sample, review))


codes_app = typer.Typer(help="Reference diagnosis codes from the judge.", no_args_is_help=True)
app.add_typer(codes_app, name="codes")


@codes_app.command("train")
def codes_train(
    language: str = typer.Option("es"),
    corpus: str = typer.Option("cowsl2h"),
    concurrency: int = typer.Option(4),
    check: int = typer.Option(0, help="Re-code a fixed sample of N coded items and report agreement."),
) -> None:
    """Code every error in the training pool against the approved taxonomy (resumable)."""
    from glotty.codes import train_codes

    _done(asyncio.run(train_codes(language, corpus, concurrency, check)))


lm_app = typer.Typer(help="Setting a concept's detector rule from native-LM margins.", no_args_is_help=True)
app.add_typer(lm_app, name="lm")


@lm_app.command("pairs")
def lm_pairs(split: str = typer.Option("dev"), language: str = typer.Option("es")) -> None:
    """Minimal pairs for every target form in the anchors -> data/lmscore/pairs-<lang>-<split>.jsonl."""
    from glotty.detect.experiment import write_pairs

    write_pairs(language, split)


@lm_app.command("score")
def lm_score(
    split: str = typer.Option("dev"),
    language: str = typer.Option("es"),
    models: str = typer.Option(
        "causal:Qwen/Qwen2.5-1.5B,mlm:dccuchile/bert-base-spanish-wwm-cased",
        help="Comma-separated causal:<hf name>[@rev] or mlm:<hf name>[@rev].",
    ),
    device: str = typer.Option("auto", help="auto, cpu, mps or cuda."),
    dtype: str = typer.Option("auto", help="auto (float16 on a GPU, float32 on CPU), float32, bfloat16 or float16."),
) -> None:
    """Score the pairs with each model (cached, resumable) and report AUC and precision per threshold."""
    from glotty.detect.experiment import score

    typer.echo(f"Report: {score(language, split, models, device, dtype)}")


@lm_app.command("rule")
def lm_rule(split: str = typer.Option("dev"), language: str = typer.Option("es")) -> None:
    """Apply the frozen rule (glotty.detect.rule) to the cached scores. Held-out: once, after freezing."""
    from glotty.detect.experiment import apply_rule

    report = apply_rule(language, split)
    typer.echo(report.read_text(encoding="utf-8"))
    typer.echo(f"Report: {report}")


ai_app = typer.Typer(help="Model providers.", no_args_is_help=True)
app.add_typer(ai_app, name="ai")


@ai_app.command("models")
def ai_models() -> None:
    """List this account's Workers AI text-generation models."""
    from glotty.ai.tools import list_cloudflare_models

    for line in list_cloudflare_models():
        typer.echo(line)


@ai_app.command("ping")
def ai_ping(models: list[str] = typer.Argument(None, help="Model refs or tiers. Default: fast and strong.")) -> None:
    """One explainer call per model: does it answer, how fast, with what."""
    from glotty.ai.tools import ping

    _done(asyncio.run(ping(models or ["fast", "strong"])))


items_app = typer.Typer(help="Practice items with answer keys (step 3).", no_args_is_help=True)
app.add_typer(items_app, name="items")


@items_app.command("generate")
def items_generate(
    concept: str = typer.Option(..., help="pret_imp or por_para."),
    per_code: int = typer.Option(10, help="Kept items wanted per taxonomy code; re-runs top up."),
    batch: int = typer.Option(5, help="Items drafted per model call."),
    model: str = typer.Option("strong", help="Drafting model: a tier or a model ref."),
    codes: str = typer.Option("", help="Comma-separated codes only (default: every code of the concept)."),
    concurrency: int = typer.Option(4),
    language: str = typer.Option("es"),
) -> None:
    """Draft items with the strong model; keep those that pass structure, morphology and the judge."""
    from glotty.items.generate import generate

    counts = asyncio.run(
        generate(language, concept, per_code, batch, model, concurrency, [c for c in codes.split(",") if c] or None)
    )
    typer.echo(", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "Nothing to do.")
    raise typer.Exit(1 if any(k.startswith("failed") for k in counts) else 0)


@items_app.command("measure")
def items_measure(
    concept: str = typer.Option("all", help="pret_imp, por_para or all."),
    device: str = typer.Option("cpu", help="cpu (as the rule was measured), mps or cuda."),
    language: str = typer.Option("es"),
    out: Path = typer.Option(None, help="Also write the report to this Markdown file."),
) -> None:
    """The frozen detector rule on the kept items: wrong options caught, keyed answers flagged."""
    from glotty.items.measure import measure, report
    from glotty.language import load_language

    keys = [s.key for s in load_language(language).concepts] if concept == "all" else [concept]
    text = "\n\n".join(report(k, measure(language, k, device=device)) for k in keys)
    typer.echo("\n" + text)
    if out:
        out.write_text(text + "\n", encoding="utf-8")


@items_app.command("speed")
def items_speed(
    n: int = typer.Option(1000, help="Synthetic answers to time."), language: str = typer.Option("es")
) -> None:
    """The synchronous verdict's latency on synthetic answers (budget: p95 under 200 ms)."""
    from glotty.items.speed import speed

    result = speed(language, n)
    typer.echo(", ".join(f"{k} {v:.1f} ms" for k, v in result.items()))
    raise typer.Exit(0 if result["p95"] < 200 else 1)


db_app = typer.Typer(help="The Postgres database.", no_args_is_help=True)
app.add_typer(db_app, name="db")


@db_app.command("seed")
def db_seed() -> None:
    """Upsert the approved taxonomy codes, the concept graph and the practice items (after `alembic upgrade head`)."""
    from glotty import db
    from glotty.seed import seed

    with db.owner_session() as s, s.begin():
        counts = seed(s)
    typer.echo("Seeded: " + ", ".join(f"{v} {k}" for k, v in counts.items()))


api_app = typer.Typer(help="The HTTP API.", no_args_is_help=True)
app.add_typer(api_app, name="api")


@api_app.command("openapi")
def api_openapi(
    out: Path = typer.Option(Path("../packages/api/openapi.json"), help="Where to write the schema."),
) -> None:
    """Write the API's OpenAPI schema, from which packages/api generates its types."""
    import json

    from glotty.api.app import app as api

    out.write_text(json.dumps(api.openapi(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    typer.echo(f"Wrote {out}")


@app.command()
def version() -> None:
    """Print the version."""
    typer.echo(__version__)
