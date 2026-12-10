"""
The gold set (§24) lives in append-only JSONL files under data/gold so it is
versioned with the code and reproducible in benchmark reports.

    items.jsonl                   responses to be labelled (no labels)
    annotations/<annotator>.jsonl one file per human annotator
    adjudications.jsonl           third-party decisions on disagreements
    model_labels/<name>.jsonl     labels written by an LLM ("silver"); same
                                  shape as annotations, never mixed with them
    generator_intent.jsonl        what a generator *meant* to produce; never
                                  shown to annotators, never used as gold
    overrides.jsonl               rulings that replace a consensus label

Records stay plain dicts, so fields round-trip unchanged, and they are written
as the TypeScript pipeline wrote them (compact JSON, UTF-8, one per line).
"""

import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Literal, NotRequired, TypedDict

from glotty.config import settings

Split = Literal["dev", "heldout"]
ItemSource = Literal["learner", "hand_written", "llm_synthetic", "legacy_synthetic"]


class GoldItem(TypedDict):
    id: str
    prompt: str
    response: str
    source: ItemSource
    # Optional note on where the item came from (e.g. generator, learner id).
    origin: NotRequired[str]
    # Pins the split, overriding the rule in split_of (e.g. anchor items kept for screening).
    split: NotRequired[Split]
    created_at: str


class Annotation(TypedDict):
    item_id: str
    annotator: str
    evaluation: str
    diagnosis_code: str | None
    # 1 = guess, 2 = fairly sure, 3 = certain.
    confidence: int
    notes: NotRequired[str]
    # Model label sets only: the model's one-line justification.
    rationale: NotRequired[str]
    annotated_at: str


def gold_dir() -> Path:
    return settings().data_dir / "gold"


def dumps(row: dict) -> str:
    """One record as JavaScript's JSON.stringify writes it."""
    return json.dumps(row, ensure_ascii=False, separators=(",", ":"))


def read_jsonl(file: Path) -> list[dict]:
    if not file.exists():
        return []
    with open(file, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def append_jsonl(file: Path, rows: list[dict]) -> None:
    if not rows:
        return
    file.parent.mkdir(parents=True, exist_ok=True)
    with open(file, "a", encoding="utf-8") as f:
        f.write("".join(dumps(r) + "\n" for r in rows))


def write_jsonl(file: Path, rows: list[dict]) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    with open(file, "w", encoding="utf-8") as f:
        f.write("".join(dumps(r) + "\n" for r in rows))


def split_of(item: dict) -> Split:
    """
    Held-out is assigned by who wrote the item, so prompts are tuned on one
    generator's items and reported on another's: items written by judge b
    (Google; origin "google:…") and real learner text are held-out, everything
    else (judge a's items, the legacy set) is dev. Deterministic, so an item
    never moves between splits.
    """
    if item.get("split"):
        return item["split"]
    return "heldout" if item.get("source") == "learner" or (item.get("origin") or "").startswith("google:") else "dev"


# JavaScript's \s, which also matches U+FEFF (Python's does not).
_SPACES = re.compile(r"[\s\ufeff]+")


def normalize_response(s: str) -> str:
    return _SPACES.sub(" ", unicodedata.normalize("NFC", s).lower()).strip(" ")


def item_id_for(prefix: str, response: str) -> str:
    return f"{prefix}-{hashlib.sha256(normalize_response(response).encode()).hexdigest()[:10]}"


def read_items() -> list[GoldItem]:
    return read_jsonl(gold_dir() / "items.jsonl")  # type: ignore[return-value]


def add_items(items: list[GoldItem]) -> list[GoldItem]:
    """Adds items, skipping any whose normalized response already exists."""
    seen = {normalize_response(i["response"]) for i in read_items()}
    fresh = []
    for item in items:
        key = normalize_response(item["response"])
        if key in seen:
            continue
        seen.add(key)
        fresh.append(item)
    append_jsonl(gold_dir() / "items.jsonl", fresh)
    return fresh


def annotator_file(annotator: str) -> Path:
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", annotator):
        raise ValueError("Annotator name must be 1-40 chars of a-z, 0-9, _ or -")
    return gold_dir() / "annotations" / f"{annotator}.jsonl"


def list_annotators() -> list[str]:
    folder = gold_dir() / "annotations"
    return [f.stem for f in sorted(folder.glob("*.jsonl"))] if folder.is_dir() else []


def read_annotations(annotator: str) -> dict[str, Annotation]:
    """Latest annotation per item for one annotator (later lines override earlier)."""
    return {a["item_id"]: a for a in read_jsonl(annotator_file(annotator))}  # type: ignore[misc]


def model_label_file(name: str) -> Path:
    if not re.fullmatch(r"[a-z0-9_.-]{1,60}", name):
        raise ValueError("Model label set name must be 1-60 chars of a-z, 0-9, _, . or -")
    return gold_dir() / "model_labels" / f"{name}.jsonl"


def read_model_labels(name: str) -> dict[str, Annotation]:
    file = model_label_file(name)
    if not file.exists():
        raise FileNotFoundError(f'No model labels named "{name}" ({file})')
    return {a["item_id"]: a for a in read_jsonl(file)}  # type: ignore[misc]


def read_model_labels_if_any(name: str) -> dict[str, Annotation]:
    """Like read_model_labels, but empty when the set does not exist yet."""
    return {a["item_id"]: a for a in read_jsonl(model_label_file(name))}  # type: ignore[misc]


def append_model_labels(name: str, labels: list[Annotation]) -> None:
    """Adds labels to a set, e.g. one at a time while a labelling run progresses."""
    append_jsonl(model_label_file(name), labels)  # type: ignore[arg-type]


def write_model_labels(name: str, labels: list[Annotation]) -> None:
    """Replaces the whole set: a model label set is imported as one batch."""
    write_jsonl(model_label_file(name), labels)  # type: ignore[arg-type]


def read_adjudications() -> dict[str, dict]:
    return {a["item_id"]: a for a in read_jsonl(gold_dir() / "adjudications.jsonl")}


def append_adjudication(a: dict) -> None:
    append_jsonl(gold_dir() / "adjudications.jsonl", [a])


def read_overrides() -> dict[str, dict]:
    """Rulings that replace the consensus label on one item."""
    return {o["item_id"]: o for o in read_jsonl(gold_dir() / "overrides.jsonl")}


def read_generator_intent() -> dict[str, dict]:
    return {g["item_id"]: g for g in read_jsonl(gold_dir() / "generator_intent.jsonl")}


def append_generator_intent(rows: list[dict]) -> None:
    append_jsonl(gold_dir() / "generator_intent.jsonl", rows)
