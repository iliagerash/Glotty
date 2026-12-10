"""
Tokens with spaCy's morphology: text, lemma, part of speech, Universal
Dependencies features, sentence number within the text, and whether a space
follows. Concept detectors (glotty.lang.concepts) read these features, not
spelling.

The annotation files under data/morph (written by annotate_file below,
as tools/morph/annotate.py did) store one record per input record:

    {"id": ..., "fields": {"<field>": [[text, lemma, pos, feats, sent, space], ...]}}
"""

import json
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True, eq=False)
class Token:
    # eq=False: tokens compare by identity, so the same word twice in a sentence stays two tokens.
    text: str
    lemma: str
    pos: str
    feats: dict[str, str] = field(default_factory=dict)
    sent: int = 0
    space: bool = True


Row = list  # [text, lemma, pos, feats, sent, space]


def parse_feats(feats: str) -> dict[str, str]:
    """ "Mood=Ind|Tense=Past" -> {"Mood": "Ind", "Tense": "Past"}."""
    return dict(f.split("=", 1) for f in feats.split("|") if "=" in f)


def to_token(row: Row) -> Token:
    text, lemma, pos, feats, sent, space = row
    return Token(text=text, lemma=lemma, pos=pos, feats=parse_feats(feats), sent=sent, space=space == 1)


def read_annotations(file: Path) -> dict[str, dict[str, list[Token]]]:
    """Annotated records by id: each field's tokens."""
    out: dict[str, dict[str, list[Token]]] = {}
    with open(file, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            record = json.loads(line)
            out[record["id"]] = {name: [to_token(r) for r in rows] for name, rows in record["fields"].items()}
    return out


def fold(word: str) -> str:
    """Accent- and case-folded text, for comparing words and lemmas."""
    return "".join(c for c in unicodedata.normalize("NFD", word) if not unicodedata.category(c).startswith("M")).lower()


def is_word(t: Token) -> bool:
    return t.pos not in ("PUNCT", "SYM", "SPACE")


def by_sentence(tokens: list[Token]) -> list[list[Token]]:
    """The tokens grouped by sentence, in order (sentence numbers with no tokens are dropped)."""
    groups: dict[int, list[Token]] = {}
    for t in tokens:
        groups.setdefault(t.sent, []).append(t)
    return [groups[k] for k in sorted(groups)]


def text_of(tokens: list[Token]) -> str:
    """The text of some tokens, as written."""
    last = len(tokens) - 1
    return "".join(t.text + (" " if t.space and i < last else "") for i, t in enumerate(tokens)).strip()


def js_length(s: str) -> int:
    """Length in UTF-16 code units, as JavaScript counts it (kept for parity with the data the TS pipeline made)."""
    return len(s.encode("utf-16-le")) // 2


# spaCy in-process -------------------------------------------------------------


@lru_cache
def nlp(model: str):
    """The spaCy pipeline for a model, loaded once (needs the `ml` extra)."""
    import spacy

    return spacy.load(model, disable=["ner"])


def rows_of(doc) -> list[Row]:
    """A spaCy Doc as annotation rows, exactly as tools/morph/annotate.py writes them."""
    sent_of = {}
    for n, sent in enumerate(doc.sents):
        for tok in sent:
            sent_of[tok.i] = n
    return [
        [t.text, t.lemma_, t.pos_, str(t.morph), sent_of.get(t.i, 0), 1 if t.whitespace_ else 0]
        for t in doc
        if not t.is_space
    ]


def annotate(texts: list[str], model: str, batch_size: int = 64) -> list[list[Token]]:
    """Tokens for each text, from the language pack's spaCy model."""
    return [[to_token(r) for r in rows_of(doc)] for doc in nlp(model).pipe(texts, batch_size=batch_size)]


def annotate_file(inp: Path, out: Path, fields: list[str], model: str, batch_size: int = 64) -> int:
    """
    Annotates the given text fields of each JSONL record in `inp`, appending
    one annotation record per input record to `out` (the format above, as
    tools/morph/annotate.py wrote it). Resumable: ids already in `out` are
    skipped. Returns the number of records annotated.
    """
    from glotty.progress import progress

    done = set()
    if out.exists():
        with open(out, encoding="utf-8") as f:
            done = {json.loads(line)["id"] for line in f if line.strip()}
    with open(inp, encoding="utf-8") as f:
        records = [json.loads(line) for line in f if line.strip()]
    todo = [r for r in records if r["id"] not in done]
    print(f"Annotating {len(todo)} records ({len(done)} already done), fields {fields}, model {model}.")
    if not todo:
        return 0

    # One flat stream of (record, field, text) so spaCy batches across records.
    jobs = [(i, f, r.get(f) or "") for i, r in enumerate(todo) for f in fields]
    pending: dict[int, dict[str, list]] = {}
    remaining = {i: len(fields) for i in range(len(todo))}
    bar = progress(len(todo), "records")
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "a", encoding="utf-8") as w:
        docs = nlp(model).pipe((text for _, _, text in jobs), batch_size=batch_size)
        for (i, f, _), doc in zip(jobs, docs, strict=True):
            pending.setdefault(i, {})[f] = rows_of(doc)
            remaining[i] -= 1
            if remaining[i] == 0:
                w.write(json.dumps({"id": todo[i]["id"], "fields": pending.pop(i)}, ensure_ascii=False) + "\n")
                bar.tick()
    bar.done()
    return len(todo)
