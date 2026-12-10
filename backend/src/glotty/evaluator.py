"""
The evaluator (§21–§26 under Workflow v2): one learner response and one
concept in, one verdict out. The detector decides; the explainer explains a
flagged form. Versioned by both, so any stored label can be traced and
re-scored.

    not_applicable  the response has no target form for the concept
    uncertain       it has target forms, but none could be swapped and judged
    incorrect       the detector flagged a form (the one it is surest of is explained)
    correct         every judged form passed (forms that could not be swapped are counted, not judged)
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

import httpx

from glotty.detect import Detection, Detector
from glotty.explain import ErrorToExplain, Explanation, explain

Evaluation = Literal["correct", "incorrect", "uncertain", "not_applicable"]


@dataclass
class Assessment:
    evaluation: Evaluation
    detection: Detection
    # Set for incorrect only.
    error_span: str | None
    correction: str | None
    explanation: Explanation | None
    evaluator_version: str


def verdict(detection: Detection) -> Evaluation:
    if detection.incorrect:
        return "incorrect"
    if detection.forms:
        return "correct"
    return "uncertain" if detection.unswappable else "not_applicable"


async def assess(
    detector: Detector,
    response: str,
    concept: str,
    prompt: str = "",
    *,
    explainer: str = "strong",
    client: httpx.AsyncClient | None = None,
    env: Mapping[str, str] | None = None,
) -> Assessment:
    # Model scoring is CPU-bound and serialized inside the detector: keep it off the event loop.
    detection = await asyncio.to_thread(detector.detect, response, concept)
    evaluation = verdict(detection)
    flag = detection.flag
    if flag is None:
        return Assessment(evaluation, detection, None, None, None, detection.version)
    error = ErrorToExplain(
        detection.language, concept, prompt, response, flag.pair.form, flag.pair.alternative, flag.pair.variant
    )
    explanation = await explain(error, explainer, client=client, env=env)
    return Assessment(
        evaluation,
        detection,
        flag.pair.form,
        flag.pair.alternative,
        explanation,
        f"{detection.version}+{explanation.version}",
    )
