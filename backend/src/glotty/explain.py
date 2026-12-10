"""
The explainer (Workflow v2, after step 5): the detector decides that a form is
wrong and what the correct form is; an LLM, through the gateway, says why to
the learner and names the contrast with a code from the concept's approved
taxonomy. It never decides whether the form is wrong.
"""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

import httpx
from pydantic import BaseModel, ConfigDict, Field

from glotty.ai.config import resolve_model
from glotty.ai.gateway import ChatMessage, Usage, complete_structured
from glotty.config import env as default_env
from glotty.config import settings
from glotty.language import LanguagePack, concept_taxonomy, load_language
from glotty.taxonomy import render_codes

# v2 (2026-10-23): rules against overstating what the learner's form means and against invented context,
# the two patterns behind most "flawed" grades of v1 in the first explainer bench.
PROMPT_ID = "explainer/v2"
# What the reply's code becomes when no code fits (NONE) or the model names one outside the taxonomy.
NO_CODE, UNKNOWN = "NONE", "UNKNOWN"


class ExplainerReply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    explanation: str
    diagnosis_code: str
    diagnosis_confidence: float = Field(ge=0, le=1)


@dataclass(frozen=True)
class ErrorToExplain:
    language: str
    concept: str
    # What the learner was responding to; empty for an unprompted message.
    prompt: str
    response: str
    # The learner's wrong form and the correct one, as the detector (or an instructor) gave them.
    form: str
    correction: str
    # The response with that one form corrected (the detector's variant). Default: the form's first occurrence replaced.
    corrected: str | None = None


@dataclass
class Explanation:
    explanation: str
    # A code of the concept's taxonomy; None when no code fits; UNKNOWN when the model named a code that does not exist.
    diagnosis_code: str | None
    diagnosis_confidence: float | None
    # Set when post-processing changed the model's code.
    adjustment: str | None
    version: str
    model: str
    latency_ms: int
    usage: Usage = field(default_factory=Usage)
    raw: ExplainerReply | None = None


def corrected_response(response: str, form: str, correction: str) -> str:
    """The response with the first whole-word occurrence of the form replaced by the correction."""
    return re.sub(rf"(?<!\w){re.escape(form)}(?!\w)", lambda _: correction, response, count=1)


def system_prompt(pack: LanguagePack, concept: str) -> str:
    spec = pack.concept(concept)
    template = (settings().prompts_dir / f"{PROMPT_ID}.md").read_text(encoding="utf-8")
    return (
        template.replace("{{LANGUAGE}}", pack.name)
        .replace("{{CONCEPT}}", spec.name.lower())
        .replace("{{CODES}}", render_codes(concept_taxonomy(pack, concept)))
        .strip()
    )


def prompt_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def user_message(e: ErrorToExplain) -> str:
    return json.dumps(
        {
            "prompt": e.prompt,
            "response": e.response,
            "learner_form": e.form,
            "correct_form": e.correction,
            "corrected_response": e.corrected or corrected_response(e.response, e.form, e.correction),
        },
        ensure_ascii=False,
    )


def post_process(reply: ExplainerReply, codes: set[str]) -> tuple[str | None, float | None, str | None]:
    """The code, its confidence and any adjustment: NONE becomes no code, a code outside the taxonomy UNKNOWN."""
    code = reply.diagnosis_code.strip()
    if code == NO_CODE:
        return None, None, None
    if code not in codes:
        return UNKNOWN, None, f"diagnosis {json.dumps(code)} not in taxonomy: UNKNOWN"
    return code, reply.diagnosis_confidence, None


async def explain(
    e: ErrorToExplain,
    model: str = "strong",
    *,
    client: httpx.AsyncClient | None = None,
    env: Mapping[str, str] | None = None,
) -> Explanation:
    env = default_env() if env is None else env
    ref = resolve_model(model, env)
    pack = load_language(e.language)
    system = system_prompt(pack, e.concept)
    messages: list[ChatMessage] = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_message(e)},
    ]
    # Headroom for reasoning models; others stop at ~150 output tokens.
    result = await complete_structured(
        ref.ref, messages, ExplainerReply, "explanation", max_tokens=4096, client=client, env=env
    )
    codes = {t.code for t in concept_taxonomy(pack, e.concept)}
    code, confidence, adjustment = post_process(result.data, codes)
    return Explanation(
        explanation=result.data.explanation,
        diagnosis_code=code,
        diagnosis_confidence=confidence,
        adjustment=adjustment,
        version=f"{PROMPT_ID}:{e.language}.{e.concept}+{prompt_hash(system)}@{ref.ref}",
        model=ref.ref,
        latency_ms=result.latency_ms,
        usage=result.usage,
        raw=result.data,
    )
