"""The governance judge (ported from tests/governance/governance.test.ts, without judge b)."""

import asyncio
import json
from typing import Literal

import httpx
import pytest
from openai import AsyncOpenAI
from pydantic import BaseModel

from glotty.governance import GovernanceConfig, GovernanceError, governance_config, governed_json


class Label(BaseModel):
    evaluation: Literal["correct", "incorrect"]


JSON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["evaluation"],
    "properties": {"evaluation": {"type": "string"}},
}
OPENAI = GovernanceConfig("judge-model", "low", "openai:judge-model#low")


def response(text='{"evaluation":"correct"}', **over):
    return {
        "id": "resp_1",
        "object": "response",
        "created_at": 0,
        "status": "completed",
        "model": "judge-model",
        "output": [
            {
                "type": "message",
                "id": "msg_1",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ],
        "usage": {
            "input_tokens": 10,
            "output_tokens": 3,
            "total_tokens": 13,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 0},
        },
        "incomplete_details": None,
        "error": None,
        **over,
    }


def call_openai(body: dict, seen: dict | None = None):
    seen = {} if seen is None else seen

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"], seen["request"] = str(request.url), json.loads(request.content)
        return httpx.Response(200, json=body)

    async def go():
        client = AsyncOpenAI(
            api_key="test", max_retries=0, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        )
        return await governed_json(
            name="gold_label",
            schema=Label,
            json_schema=JSON_SCHEMA,
            instructions="sys",
            input="item",
            config=OPENAI,
            openai=client,
        )

    return asyncio.run(go())


def test_governed_json_sends_a_strict_unstored_responses_request_and_validates_the_answer():
    seen: dict = {}
    result = call_openai(response(), seen)
    req = seen["request"]
    assert seen["url"].endswith("/responses")
    assert (req["model"], req["instructions"], req["input"], req["store"]) == ("judge-model", "sys", "item", False)
    assert req["reasoning"] == {"effort": "low"}
    assert req["text"] == {
        "format": {"type": "json_schema", "name": "gold_label", "schema": JSON_SCHEMA, "strict": True}
    }
    assert result.data == Label(evaluation="correct")
    assert result.ref == "openai:judge-model#low"
    assert (result.usage.input_tokens, result.usage.output_tokens) == (10, 3)


def test_governed_json_fails_loudly_on_an_incomplete_response():
    with pytest.raises(GovernanceError, match="max_output_tokens"):
        call_openai(response(status="incomplete", incomplete_details={"reason": "max_output_tokens"}))


def test_governed_json_fails_loudly_when_the_answer_does_not_match_the_schema():
    with pytest.raises(GovernanceError):
        call_openai(response('{"evaluation":"maybe"}'))
    with pytest.raises(GovernanceError):
        call_openai(response("not json"))


def test_governance_config_requires_a_key_and_a_model_and_validates_the_effort():
    with pytest.raises(GovernanceError, match="OPENAI_API_KEY"):
        governance_config({"GLOTTY_GOVERNANCE_MODEL": "m"})
    with pytest.raises(GovernanceError, match="GLOTTY_GOVERNANCE_MODEL"):
        governance_config({"OPENAI_API_KEY": "k"})
    with pytest.raises(GovernanceError, match="EFFORT"):
        governance_config({"OPENAI_API_KEY": "k", "GLOTTY_GOVERNANCE_MODEL": "m", "GLOTTY_GOVERNANCE_EFFORT": "huge"})
    c = governance_config({"OPENAI_API_KEY": "k", "GLOTTY_GOVERNANCE_MODEL": "m"})
    assert (c.model, c.effort, c.ref) == ("m", None, "openai:m")
    assert (
        governance_config(
            {"OPENAI_API_KEY": "k", "GLOTTY_GOVERNANCE_MODEL": "m", "GLOTTY_GOVERNANCE_EFFORT": "high"}
        ).ref
        == "openai:m#high"
    )
