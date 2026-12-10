"""
Practice items and the synchronous verdict (§22). GET /v1/items hands out
items without their answer key; POST /v1/items/{id}/answer checks an answer
against the key (glotty.items.check) with no model call, then reveals the key.
Signed-in users only.

Answers are not recorded yet: an event needs the session and policy fields
(steps 4 and 6).
"""

import random
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from glotty import db
from glotty.auth.routes import CurrentUser
from glotty.items import Distractor, Format, Item
from glotty.items.check import SyncEvaluation, check
from glotty.lang.morph import Token, annotate
from glotty.language import load_language
from glotty.models import Item as ItemRow

router = APIRouter(prefix="/v1/items", tags=["items"])
DB = Annotated[Session, Depends(db.get_session)]


def analyze(language: str, text: str) -> list[Token]:
    return annotate([text], load_language(language).spacy_model)[0]


def get_analyzer() -> Callable[[str, str], list[Token]]:
    """The dependency the answer check reads morphology with (spaCy), so tests can substitute one."""
    return analyze


Analyzer = Annotated[Callable[[str, str], list[Token]], Depends(get_analyzer)]


class ItemOut(BaseModel):
    id: str
    language: str
    concept: str
    level: str
    formats: list[Format]
    context: str
    # One sentence with one blank, written ___.
    sentence: str
    # The infinitive a cloze gives; None for por/para.
    lemma: str | None
    # The choices for the choice format.
    options: list[str]


class AnswerIn(BaseModel):
    format: Format
    response: str = Field(max_length=200)


class AnswerOut(BaseModel):
    evaluation: SyncEvaluation
    eval_path: Literal["sync"] = "sync"
    # The code the wrong answer reveals (a distractor), else None.
    diagnosis_code: str | None
    note: str | None
    # The key, revealed once the learner has answered.
    answers: list[str]
    evaluator_version: str


def to_item(row: ItemRow) -> Item:
    return Item(
        id=row.id,
        language=row.language,
        concept=row.concept,
        level=row.level,
        formats=row.formats,
        code=row.code,
        context=row.content["context"],
        sentence=row.content["sentence"],
        lemma=row.content.get("lemma"),
        answers=row.answer_key["answers"],
        distractors=[Distractor.model_validate(d) for d in row.answer_key["distractors"]],
        values=row.answer_key.get("values") or {},
        generator_version=row.generator_version,
        validation=row.validation,
    )


def to_out(item: Item) -> ItemOut:
    return ItemOut(
        id=item.id,
        language=item.language,
        concept=item.concept,
        level=item.level,
        formats=item.formats,
        context=item.context,
        sentence=item.sentence,
        lemma=item.lemma,
        options=item.options,
    )


@router.get("")
def list_items(
    session: DB,
    user: CurrentUser,
    concept: str,
    language: str = "es",
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[ItemOut]:
    """A random set of the concept's active items."""
    rows = session.scalars(
        select(ItemRow).where(ItemRow.language == language, ItemRow.concept == concept, ItemRow.retired_at.is_(None))
    ).all()
    picked = random.sample(list(rows), min(limit, len(rows)))
    return [to_out(to_item(r)) for r in picked]


@router.post("/{item_id}/answer")
def answer(item_id: str, body: AnswerIn, session: DB, user: CurrentUser, analyzer: Analyzer) -> AnswerOut:
    row = session.get(ItemRow, item_id)
    if row is None or row.retired_at is not None:
        raise HTTPException(404, "No such item")
    item = to_item(row)
    if body.format not in item.formats:
        raise HTTPException(422, f"This item has no {body.format} format")
    # A choice is one of the options; only a typed cloze answer is read by morphology.
    morphology = (lambda text: analyzer(item.language, text)) if body.format == "cloze" else None
    result = check(item, body.response, morphology)
    return AnswerOut(
        evaluation=result.evaluation,
        diagnosis_code=result.diagnosis_code,
        note=result.note,
        answers=item.answers,
        evaluator_version=result.version,
    )
