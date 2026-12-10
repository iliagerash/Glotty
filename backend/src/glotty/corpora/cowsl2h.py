"""
COWS-L2H, the UC Davis Corpus of Written Spanish, L2 and Heritage Speakers
(Apache-2.0, https://github.com/ucdaviscl/cowsl2h), after morph-prep and
spaCy annotation: essays with both instructor corrections, tokenised and
tagged.
"""

import csv
import json
import math
import re
from pathlib import Path

from glotty.config import settings
from glotty.corpora.types import Corpus, CorpusEssay
from glotty.gold.store import dumps
from glotty.lang.morph import annotate_file, read_annotations
from glotty.progress import progress

# Spanish versions of the corpus prompts.
PROMPTS = {
    "famous": "Escribe un texto sobre una persona famosa.",
    "vacation": "Escribe un texto sobre tu plan de vacaciones perfecto.",
    "special": "Escribe un texto sobre una persona especial en tu vida.",
    "terrible": "Escribe un texto sobre una historia terrible.",
    "yourself": "Escribe un texto para describirte.",
    "beautiful": "Escribe un texto sobre una historia bonita.",
    "place_you_dislike": "Escribe un texto sobre un lugar que no te gusta.",
    "chaplin": "Describe la escena del fragmento de «The Kid», de Chaplin, que acabas de ver.",
}

L1_CODES = {
    "english": "en", "spanish": "es", "chinese": "zh", "mandarin": "zh", "cantonese": "yue", "korean": "ko",
    "vietnamese": "vi", "tagalog": "tl", "hindi": "hi", "arabic": "ar", "japanese": "ja", "french": "fr",
    "german": "de", "portuguese": "pt", "russian": "ru",
}  # fmt: skip


def l1_codes(value: str) -> list[str]:
    """ "English,Other" -> ["en", "other"]."""
    names = (s.strip().lower() for s in re.split(r"[,;/]", value))
    return [L1_CODES.get(s, s) for s in names if s]


def level(course: float) -> str | None:
    """
    Course -> approximate CEFR level. SPA 1-2 are first-year courses; SPA 3 (end
    of first year) and the second-year SPA 21-24 are the closest to B1, which is
    what the anchor sets have used; SPA 31-33 are heritage courses. An
    approximation: COWS-L2H records courses, not tested levels.
    """
    if course >= 30:
        return "heritage"
    if course == 1:
        return "A1"
    if course == 2:
        return "A2"
    if course == 3 or 21 <= course <= 24:
        return "B1"
    return None


def _course(value) -> float:
    m = re.search(r"\d+", str(value if value is not None else ""))
    return float(m.group()) if m else math.nan


def read_essays() -> list[CorpusEssay]:
    morph = settings().data_dir / "morph"
    tokens = read_annotations(morph / "cowsl2h.jsonl")
    out = []
    with open(morph / "cowsl2h-input.jsonl", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            t = tokens.get(r["id"])
            course = _course(r.get("course"))
            if not t or r.get("topic") not in PROMPTS or math.isnan(course):
                continue
            corrections = [
                c
                for c in (
                    t.get("corrected1") if r.get("corrected1") else None,
                    t.get("corrected2") if r.get("corrected2") else None,
                )
                if c
            ]
            if not corrections:
                continue
            out.append(
                CorpusEssay(
                    id=r["id"],
                    student=r["student"],
                    l1=l1_codes(r.get("l1") or ""),
                    level=level(course),
                    prompt=PROMPTS[r["topic"]],
                    essay=t["essay"],
                    corrections=corrections,
                    meta={"topic": r["topic"], "quarter": r.get("quarter"), "course": f"SPA {int(course)}"},
                )
            )
    return out


def _trim(s: str) -> str:
    """JavaScript's trim(): also strips a byte-order mark, which Python's strip() keeps."""
    return re.sub(r"^[\s\ufeff]+|[\s\ufeff]+$", "", s)


def _read_csv(file: Path) -> list[dict[str, str]]:
    """Rows as dicts by header; lines with a single field (blank lines) are skipped, as the TypeScript reader did."""
    with open(file, encoding="utf-8", newline="") as f:
        header, *body = list(csv.reader(f))
    return [dict(zip(header, r + [""] * (len(header) - len(r)), strict=False)) for r in body if len(r) > 1]


def prepare(source: Path, model: str) -> None:
    """
    From a clone of ucdaviscl/cowsl2h: one JSONL record per essay with its text,
    both instructor corrections and the metadata the importers filter on
    (data/morph/cowsl2h-input.jsonl), then its spaCy annotation
    (data/morph/cowsl2h.jsonl; resumable). The corpus's id column is the
    student; an essay's id is student-topic-quarter. Both files are git-ignored.
    """
    morph = settings().data_dir / "morph"
    files = sorted((source / "csv").glob("*.csv"))
    seen, out = set(), []
    bar = progress(len(files), "reading COWS-L2H")
    for file in files:
        for r in _read_csv(file):
            essay = _trim(r.get("essay", ""))
            topic = _trim(r.get("prompt", ""))
            eid = f"{r.get('id', '')}-{topic}-{r.get('quarter', '')}"
            if not r.get("id") or not essay or eid in seen:
                continue
            seen.add(eid)
            row = {"id": eid, "student": r["id"], "topic": topic, "quarter": r.get("quarter"), "course": r.get("course"),
                   "l1": r.get("l1 language"), "essay": essay,
                   "corrected1": _trim(r.get("corrected1", "")), "corrected2": _trim(r.get("corrected2", ""))}  # fmt: skip
            # JSON.stringify left out missing columns; so does this.
            out.append({k: v for k, v in row.items() if v is not None})
        bar.tick()
    bar.done()
    inp = morph / "cowsl2h-input.jsonl"
    inp.parent.mkdir(parents=True, exist_ok=True)
    inp.write_text("".join(dumps(r) + "\n" for r in out), encoding="utf-8")
    print(f"{len(out)} essays -> {inp}")
    annotate_file(inp, morph / "cowsl2h.jsonl", ["essay", "corrected1", "corrected2"], model)


cowsl2h = Corpus(
    key="cowsl2h",
    name="COWS-L2H",
    language="es",
    read_essays=read_essays,
    origin=lambda e: f"COWS-L2H student {e.student}, essay {e.id} ({e.meta['course']})",
    prepare=prepare,
)
