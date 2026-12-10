"""The explainer and the evaluator's verdict (the detector decides, the explainer explains)."""

import asyncio
import json

import httpx

from glotty.detect import Detection, FormScore
from glotty.detect.pairs import Pair
from glotty.evaluator import assess, verdict
from glotty.explain import ErrorToExplain, ExplainerReply, corrected_response, explain, post_process, system_prompt
from glotty.language import load_language

ENV = {"CLOUDFLARE_ACCOUNT_ID": "acct", "CLOUDFLARE_API_TOKEN": "tok", "GLOTTY_MODEL_STRONG": "cloudflare:@cf/test/x"}
CODES = {"ASP.01", "ASP.02"}


def reply(code: str, confidence: float = 0.8) -> ExplainerReply:
    return ExplainerReply(
        explanation="Use *era*: it describes the scene.", diagnosis_code=code, diagnosis_confidence=confidence
    )


def test_post_process_keeps_a_known_code_and_maps_the_rest():
    assert post_process(reply("ASP.01"), CODES) == ("ASP.01", 0.8, None)
    assert post_process(reply("NONE"), CODES) == (None, None, None)
    code, confidence, adjustment = post_process(reply("PI.04"), CODES)
    assert (code, confidence) == ("UNKNOWN", None) and "not in taxonomy" in adjustment


def test_corrected_response_replaces_the_first_whole_word_only():
    assert corrected_response("Fue para ayer, para él.", "para", "por") == "Fue por ayer, para él."
    assert corrected_response("Comparar para", "para", "por") == "Comparar por"


def test_system_prompt_names_the_concept_and_lists_its_codes():
    text = system_prompt(load_language("es"), "pret_imp")
    assert "learner of Spanish" in text and "{{" not in text
    assert "ASP.01" in text and "PRP.01" not in text


def test_explain_sends_the_settled_error_and_versions_the_result():
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        content = json.dumps({"explanation": "Use *era*.", "diagnosis_code": "ASP.01", "diagnosis_confidence": 0.9})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            e = ErrorToExplain("es", "pret_imp", "", "Fue una noche oscura.", "Fue", "Era")
            return await explain(e, client=client, env=ENV)

    result = asyncio.run(go())
    user = json.loads(sent[0]["messages"][1]["content"])
    assert user["corrected_response"] == "Era una noche oscura."
    assert (user["learner_form"], user["correct_form"]) == ("Fue", "Era")
    assert (result.diagnosis_code, result.diagnosis_confidence) == ("ASP.01", 0.9)
    assert result.version.startswith("explainer/v2:es.pret_imp+") and result.version.endswith("@cloudflare:@cf/test/x")


def detection(forms: list[FormScore], unswappable: int = 0) -> Detection:
    return Detection("es", "pret_imp", "Fue una noche.", forms, unswappable, models=["m"])


FLAGGED = FormScore(Pair(0, "Fue", "Era", "Era una noche."), {"m": 5.0}, True)
PASSED = FormScore(Pair(0, "Fue", "Era", "Era una noche."), {"m": 1.0}, False)


def test_the_verdict_comes_from_the_detector():
    assert verdict(detection([FLAGGED])) == "incorrect"
    assert verdict(detection([PASSED], unswappable=1)) == "correct"
    assert verdict(detection([], unswappable=1)) == "uncertain"
    assert verdict(detection([])) == "not_applicable"


class StubDetector:
    def __init__(self, d: Detection):
        self.d = d

    def detect(self, response: str, concept: str) -> Detection:
        return self.d


def test_assess_explains_only_a_flagged_form():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        content = json.dumps({"explanation": "Use *era*.", "diagnosis_code": "ASP.01", "diagnosis_confidence": 0.9})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    async def go(d: Detection):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await assess(StubDetector(d), "Fue una noche.", "pret_imp", client=client, env=ENV)

    a = asyncio.run(go(detection([FLAGGED])))
    assert (a.evaluation, a.error_span, a.correction, a.explanation.diagnosis_code) == (
        "incorrect",
        "Fue",
        "Era",
        "ASP.01",
    )
    assert a.evaluator_version.startswith("lm-rule/v1+explainer/v2:es.pret_imp+")
    assert len(calls) == 1
    a = asyncio.run(go(detection([PASSED])))
    assert (a.evaluation, a.explanation, a.evaluator_version) == ("correct", None, "lm-rule/v1")
    assert len(calls) == 1
