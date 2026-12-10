"""The gateway, model routing and JSON extraction (ported from tests/ai/*.test.ts)."""

import asyncio
import json
from typing import Literal

import httpx
import pytest
from pydantic import BaseModel

from glotty.ai import gateway
from glotty.ai.config import model_for_tier, parse_model_ref
from glotty.ai.gateway import GatewayError, SchemaError, complete_structured
from glotty.ai.json import extract_json

# --- config ---


def test_tier_effort_comes_from_its_own_variable_and_is_recorded_in_the_ref():
    fast = model_for_tier(
        "fast", {"GLOTTY_MODEL_FAST": "cloudflare:@cf/openai/gpt-oss-20b", "GLOTTY_EFFORT_FAST": "low"}
    )
    assert (fast.model, fast.reasoning_effort, fast.ref) == (
        "@cf/openai/gpt-oss-20b",
        "low",
        "cloudflare:@cf/openai/gpt-oss-20b#low",
    )


def test_rejects_a_tier_with_both_an_effort_suffix_and_an_effort_variable():
    env = {"GLOTTY_MODEL_STRONG": "cloudflare:@cf/moonshotai/kimi-k2.6#none", "GLOTTY_EFFORT_STRONG": "low"}
    with pytest.raises(ValueError, match="use one or the other"):
        model_for_tier("strong", env)


def test_rejects_an_unknown_effort_variable():
    with pytest.raises(ValueError, match="Invalid GLOTTY_EFFORT_FAST"):
        model_for_tier(
            "fast", {"GLOTTY_MODEL_FAST": "cloudflare:@cf/openai/gpt-oss-20b", "GLOTTY_EFFORT_FAST": "turbo"}
        )


def test_tiers_come_only_from_the_environment():
    env = {
        "GLOTTY_MODEL_FAST": "cloudflare:@cf/openai/gpt-oss-20b#low",
        "GLOTTY_MODEL_STRONG": "cloudflare:@cf/moonshotai/kimi-k2.6#none",
    }
    assert model_for_tier("fast", env).reasoning_effort == "low"
    assert model_for_tier("strong", env).reasoning_effort == "none"


def test_an_unset_tier_fails_loudly_instead_of_falling_back():
    with pytest.raises(ValueError, match="GLOTTY_MODEL_STRONG is not set"):
        model_for_tier("strong", {})


def test_a_tier_ref_without_a_suffix_leaves_the_provider_default_effort():
    strong = model_for_tier("strong", {"GLOTTY_MODEL_STRONG": "cloudflare:@cf/zai-org/glm-5.3"})
    assert (strong.model, strong.reasoning_effort) == ("@cf/zai-org/glm-5.3", None)


def test_rejects_more_than_one_effort_suffix():
    with pytest.raises(ValueError, match="reasoning effort"):
        parse_model_ref("cloudflare:@cf/x#low#high")


def test_a_model_ref_can_carry_a_workers_ai_adapter_after_plus():
    ref = "cloudflare:@cf/qwen/qwen2.5-coder-32b-instruct+glotty-evaluator-v1"
    m = parse_model_ref(ref)
    assert (m.provider, m.model, m.lora, m.ref) == (
        "cloudflare",
        "@cf/qwen/qwen2.5-coder-32b-instruct",
        "glotty-evaluator-v1",
        ref,
    )
    with pytest.raises(ValueError, match="only supported on cloudflare"):
        parse_model_ref("openai-compat:gpt-x+adapter")
    with pytest.raises(ValueError, match="Invalid adapter"):
        parse_model_ref("cloudflare:@cf/a/b+")


# --- json ---


def test_extract_json():
    assert extract_json('{"a":1}') == {"a": 1}
    assert extract_json('Here you go:\n```json\n{"a": [1, 2]}\n```') == {"a": [1, 2]}
    assert extract_json('<think>maybe {"a":0}</think>\n{"a":2}') == {"a": 2}
    assert extract_json('Answer: {"s": "a } b", "n": {"x": 1}} trailing') == {"s": "a } b", "n": {"x": 1}}
    assert extract_json("no json here") is None


# --- gateway ---

ENV = {"CLOUDFLARE_ACCOUNT_ID": "acct", "CLOUDFLARE_API_TOKEN": "tok"}


class Verdict(BaseModel):
    verdict: Literal["yes", "no"]


MESSAGES = [{"role": "user", "content": "?"}]


class Mock:
    """Replies in order; records each request's URL and JSON body."""

    def __init__(self, *replies):
        self.replies, self.calls, self.urls = list(replies), [], []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        self.calls.append(json.loads(request.content))
        if not self.replies:
            raise AssertionError("unexpected call")
        status, body = self.replies.pop(0)
        return httpx.Response(status, text=body if isinstance(body, str) else json.dumps(body))


def chat(content) -> tuple[int, dict]:
    return 200, {"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


def structured(mock: Mock, model: str, env=ENV, messages=MESSAGES):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client:
            return await complete_structured(model, messages, Verdict, "t", client=client, env=env)

    return asyncio.run(go())


def test_returns_validated_data_and_sends_a_json_schema_response_format():
    mock = Mock(chat('{"verdict":"yes"}'))
    r = structured(mock, "cloudflare:@cf/test/a")
    assert (r.data, r.attempts) == (Verdict(verdict="yes"), 1)
    assert mock.calls[0]["response_format"]["type"] == "json_schema"
    assert mock.calls[0]["response_format"]["json_schema"]["schema"]["additionalProperties"] is False
    assert mock.calls[0]["model"] == "@cf/test/a"


def test_accepts_a_reply_whose_content_is_already_a_parsed_object():
    r = structured(Mock((200, {"choices": [{"message": {"content": {"verdict": "no"}}}]})), "cloudflare:@cf/test/obj")
    assert r.data == Verdict(verdict="no")


def test_retries_once_with_the_validation_error_then_succeeds():
    mock = Mock(chat('{"verdict":"maybe"}'), chat('{"verdict":"no"}'))
    r = structured(mock, "cloudflare:@cf/test/b")
    assert (r.data, r.attempts, r.usage.input_tokens) == (Verdict(verdict="no"), 2, 20)
    assert "not valid" in mock.calls[1]["messages"][-1]["content"]


def test_fails_loudly_after_two_invalid_replies():
    with pytest.raises(SchemaError):
        structured(Mock(chat("nope"), chat("still nope")), "cloudflare:@cf/test/c")


def test_drops_response_format_when_the_model_rejects_it():
    mock = Mock((400, "response_format is not supported"), chat('{"verdict":"yes"}'))
    assert structured(mock, "cloudflare:@cf/test/d").data == Verdict(verdict="yes")
    assert "response_format" not in mock.calls[1]
    gateway._no_response_format.discard("cloudflare:@cf/test/d")


def test_retries_rate_limits_and_server_errors_then_surfaces_them(monkeypatch):
    monkeypatch.setattr(gateway, "RETRY_DELAY", 0)
    mock = Mock((429, "Capacity temporarily exceeded"), (503, "busy"), chat('{"verdict":"yes"}'))
    assert structured(mock, "cloudflare:@cf/test/e").data == Verdict(verdict="yes")
    assert len(mock.calls) == 3
    with pytest.raises(GatewayError, match="HTTP 500"):
        structured(Mock(*[(500, "boom")] * gateway.CHAT_ATTEMPTS), "cloudflare:@cf/test/e")


def test_does_not_retry_a_client_error():
    mock = Mock((401, "bad token"))
    with pytest.raises(GatewayError, match="HTTP 401"):
        structured(mock, "cloudflare:@cf/test/e")
    assert len(mock.calls) == 1


def test_refuses_to_run_without_credentials():
    with pytest.raises(GatewayError, match="CLOUDFLARE_API_TOKEN"):
        structured(Mock(), "cloudflare:@cf/test/f", env={"CLOUDFLARE_ACCOUNT_ID": "acct"})


def test_sends_reasoning_effort_from_a_suffix_and_strips_it_from_the_model_id():
    mock = Mock(chat('{"verdict":"yes"}'), chat('{"verdict":"yes"}'))
    structured(mock, "cloudflare:@cf/test/g#low")
    structured(mock, "cloudflare:@cf/test/h")
    assert (mock.calls[0]["model"], mock.calls[0]["reasoning_effort"]) == ("@cf/test/g", "low")
    assert "reasoning_effort" not in mock.calls[1]


def test_rejects_an_unknown_effort_suffix():
    with pytest.raises(ValueError, match="reasoning effort"):
        structured(Mock(), "cloudflare:@cf/test/i#turbo")


def test_explains_an_empty_reply_when_reasoning_used_the_whole_budget_without_retrying():
    # Workers AI shape for gemma-4 / glm-4.7-flash: content null, reasoning set, finish "length".
    mock = Mock(
        (
            200,
            {"choices": [{"finish_reason": "length", "message": {"content": None, "reasoning": '{"verdict":"yes"}'}}]},
        )
    )
    with pytest.raises(GatewayError, match="reasoning used the whole max_tokens"):
        structured(mock, "cloudflare:@cf/test/j")
    assert len(mock.calls) == 1


def test_never_takes_the_answer_from_the_reasoning_field():
    # qwen3-30b with reasoning_effort=none: finish "stop", JSON only in `reasoning_content`.
    mock = Mock(
        (
            200,
            {
                "choices": [
                    {"finish_reason": "stop", "message": {"content": "", "reasoning_content": '{"verdict":"yes"}'}}
                ]
            },
        )
    )
    with pytest.raises(GatewayError, match="Empty completion"):
        structured(mock, "cloudflare:@cf/test/k")


def test_fails_on_truncated_json_instead_of_retrying_into_the_same_limit():
    mock = Mock((200, {"choices": [{"finish_reason": "length", "message": {"content": '{"verdict":"y'}}]}))
    with pytest.raises(GatewayError, match="truncated"):
        structured(mock, "cloudflare:@cf/test/l")
    assert len(mock.calls) == 1


def test_a_model_with_an_adapter_goes_to_ai_run_in_raw_mode_with_the_chat_template():
    mock = Mock((200, {"result": {"response": '{"verdict":"yes"}'}, "success": True}))
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
    r = structured(mock, "cloudflare:@cf/qwen/qwen-test+my-adapter", messages=messages)
    assert r.data == Verdict(verdict="yes")
    assert mock.urls[0].endswith("/ai/run/@cf/qwen/qwen-test")
    sent = mock.calls[0]
    assert (sent["raw"], sent["lora"]) == (True, "my-adapter")
    assert sent["prompt"] == "<|im_start|>system\nS<|im_end|>\n<|im_start|>user\nU<|im_end|>\n<|im_start|>assistant\n"
