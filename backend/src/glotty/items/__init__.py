"""
Practice items (step 3): short Spanish passages with one blank, written ahead
of time with their answer key, so a learner's answer gets a verdict without a
model call (glotty.items.check, §22).

Every item tests one concept and names the taxonomy code its wrong option
reveals: choosing *llegué* for a single interrupted arrival shows ASP.02. The
context around the blank fixes the meaning, which is what free essays lack.

Items live in data/items/<lang>/<concept>.jsonl (reviewed in git, loaded by
`glotty db seed`); drafts that failed validation go to rejected-<concept>.jsonl
with the reason. Formats:

    choice  pick one of the options (the answers and the distractors)
    cloze   type the form; for a verb, the infinitive is given (lemma)
"""

import hashlib
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from glotty.config import settings
from glotty.gold.store import append_jsonl, read_jsonl
from glotty.lang.morph import Token

BLANK = "___"
Format = Literal["choice", "cloze"]


class Distractor(BaseModel):
    form: str
    # The taxonomy code a learner who chooses this form shows.
    code: str


class Item(BaseModel):
    id: str
    language: str
    concept: str
    level: str = "B1"
    formats: list[Format]
    # The code the item tests: the contrast its distractor reveals.
    code: str
    # Spanish text before the sentence with the blank; it fixes the meaning. May be empty.
    context: str
    # One Spanish sentence with exactly one BLANK.
    sentence: str
    # The infinitive a cloze gives for a verb; None for por/para.
    lemma: str | None = None
    answers: list[str]
    distractors: list[Distractor]
    # For a feature-swap concept, each keyed form's value of the concept's feature (llegaba: Imp, llegué: Past).
    values: dict[str, str] = Field(default_factory=dict)
    generator_version: str
    # How the item passed: structure, morphology, the judge (glotty.items.generate).
    validation: dict = Field(default_factory=dict)

    @property
    def options(self) -> list[str]:
        """The choices, in a fixed order that does not give away the answer (alphabetical)."""
        return sorted({*self.answers, *(d.form for d in self.distractors)}, key=str.lower)

    def text(self, form: str) -> str:
        """The passage with the blank filled."""
        return passage(self.context, fill(self.sentence, form))


def item_id(language: str, concept: str, context: str, sentence: str, answer: str) -> str:
    digest = hashlib.sha256(f"{context}\n{sentence}\n{answer}".encode()).hexdigest()[:10]
    return f"{language}-{concept}-{digest}"


def fill(sentence: str, form: str) -> str:
    return sentence.replace(BLANK, form, 1)


def passage(context: str, sentence: str) -> str:
    return f"{context} {sentence}".strip() if context else sentence


def blank_offset(item: Item) -> int:
    """Where the blank starts in the item's passage."""
    return (len(item.context) + 1 if item.context else 0) + item.sentence.index(BLANK)


def token_at(tokens: list[Token], text: str, offset: int) -> int | None:
    """The index of the token that starts at a character offset of the text it was annotated from."""
    cursor = 0
    for i, t in enumerate(tokens):
        start = text.find(t.text, cursor)
        if start < 0:
            return None
        if start == offset:
            return i
        if start > offset:
            return None
        cursor = start + len(t.text)
    return None


def normalize_space(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


# --- files ------------------------------------------------------------------


def items_dir(language: str) -> Path:
    return settings().data_dir / "items" / language


def items_file(language: str, concept: str) -> Path:
    return items_dir(language) / f"{concept}.jsonl"


def rejected_file(language: str, concept: str) -> Path:
    return items_dir(language) / f"rejected-{concept}.jsonl"


def read_item_file(language: str, concept: str) -> list[Item]:
    return [Item.model_validate(r) for r in read_jsonl(items_file(language, concept))]


def append_items(language: str, concept: str, items: list[Item]) -> None:
    append_jsonl(items_file(language, concept), [i.model_dump() for i in items])
