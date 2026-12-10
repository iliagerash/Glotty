"""
POST /v1/detect: one response and one concept in, the detector's flags out
(the word, its counterpart, each model's margin, the rule version). Signed-in
users only. Scoring is CPU-bound and serialized inside the detector; FastAPI
runs this endpoint in its thread pool, so the event loop stays free.
"""

import threading
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from glotty.auth.routes import CurrentUser
from glotty.config import settings
from glotty.detect import Detection, Detector
from glotty.evaluator import Evaluation, verdict

router = APIRouter(prefix="/v1", tags=["detector"])

_detectors: dict[str, Detector] = {}
_lock = threading.Lock()


def detector_for(language: str) -> Detector:
    """One detector per language and process, created on first use."""
    with _lock:
        if language not in _detectors:
            _detectors[language] = Detector(language, device=settings().detector_device, dtype="float32")
        return _detectors[language]


def get_detector() -> Callable[[str], Detector]:
    """The dependency endpoints use, so tests can substitute a detector without models."""
    return detector_for


class DetectIn(BaseModel):
    response: str = Field(min_length=1, max_length=2000)
    concept: str = Field(examples=["pret_imp", "por_para"])
    language: str = "es"


class FormOut(BaseModel):
    index: int
    form: str
    alternative: str
    # log P(with the alternative) - log P(as written), per model, in nats.
    margins: dict[str, float]
    flagged: bool


class DetectOut(BaseModel):
    evaluation: Evaluation
    # The flagged form the rule is surest of, if any.
    flag: FormOut | None
    forms: list[FormOut]
    unswappable: int
    rule_version: str
    models: list[str]


def _form(f) -> FormOut:
    return FormOut(
        index=f.pair.index, form=f.pair.form, alternative=f.pair.alternative, margins=f.margins, flagged=f.flagged
    )


def to_out(d: Detection) -> DetectOut:
    return DetectOut(
        evaluation=verdict(d),
        flag=_form(d.flag) if d.flag else None,
        forms=[_form(f) for f in d.forms],
        unswappable=d.unswappable,
        rule_version=d.version,
        models=d.models,
    )


@router.post("/detect")
def detect(
    body: DetectIn, user: CurrentUser, detectors: Annotated[Callable[[str], Detector], Depends(get_detector)]
) -> DetectOut:
    try:
        detector = detectors(body.language)
        detector.pack.concept(body.concept)
    except (FileNotFoundError, KeyError) as err:
        raise HTTPException(422, str(err).strip("'\"")) from None
    return to_out(detector.detect(body.response, body.concept))
