"""
The model gateway (§36). Every product LLM call goes through here. Ported from
src/lib/ai/gateway.ts.

- No product code is tied to a provider: callers pass a tier or a model ref.
- Structured calls are validated against a pydantic model. A response that
  does not validate is retried once with the validation error, then fails loudly.
- There is no silent fallback. A failure is a raised error, and the caller
  decides whether that means "uncertain", "retry later" or "abort".
"""

import asyncio
import json
import re
import time
from collections.abc import Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Literal, TypedDict

import httpx
from pydantic import BaseModel, ValidationError

from glotty.ai.config import ModelRef, resolve_model
from glotty.ai.json import extract_json
from glotty.config import env as default_env


class ChatMessage(TypedDict):
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass
class Completion:
    text: str
    model: ModelRef
    latency_ms: int
    usage: Usage = field(default_factory=Usage)
    # "stop", "length", ... as reported by the provider; None if absent.
    finish_reason: str | None = None


@dataclass
class Structured[T: BaseModel](Completion):
    data: T | None = None
    # Number of attempts used, 1 or 2.
    attempts: int = 1


class GatewayError(Exception):
    def __init__(self, message: str, model: str, status: int | None = None):
        super().__init__(message)
        self.model, self.status = model, status


class SchemaError(Exception):
    def __init__(self, message: str, model: str, raw_text: str):
        super().__init__(message)
        self.model, self.raw_text = model, raw_text


DEFAULT_MAX_TOKENS = 1024
# A freshly uploaded adapter is not on every inference node yet: those answer 404 "The model <id>
# does not exist" for a while. Rate limits and server errors are retried the same way.
LORA_ATTEMPTS = 5
# Workers AI answers 429 (rate limit, "capacity temporarily exceeded") under load; retried with backoff.
CHAT_ATTEMPTS = 5
# Seconds before the first retry; doubled each time.
RETRY_DELAY = 1.0

# Models that rejected `response_format` once; we stop sending it to them.
_no_response_format: set[str] = set()


@asynccontextmanager
async def _client(client: httpx.AsyncClient | None):
    if client is not None:
        yield client
    else:
        async with httpx.AsyncClient(timeout=180) as c:
            yield c


def _endpoint(model: ModelRef, env: Mapping[str, str]) -> tuple[str, dict[str, str]]:
    if model.provider == "cloudflare":
        account, token = env.get("CLOUDFLARE_ACCOUNT_ID"), env.get("CLOUDFLARE_API_TOKEN")
        if not account or not token:
            raise GatewayError("CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN must be set", model.ref)
        return (
            f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1/chat/completions",
            {"Authorization": f"Bearer {token}"},
        )
    base, key = env.get("OPENAI_COMPAT_BASE_URL"), env.get("OPENAI_COMPAT_API_KEY")
    if not base or not key:
        raise GatewayError("OPENAI_COMPAT_BASE_URL and OPENAI_COMPAT_API_KEY must be set", model.ref)
    return f"{base.rstrip('/')}/chat/completions", {"Authorization": f"Bearer {key}"}


def chat_template(model: str, messages: list[ChatMessage]) -> str:
    """
    The prompt text a chat template turns messages into. A LoRA adapter on
    Workers AI runs in raw mode, so the prompt must be in the template it was
    trained with. Only templates in use are here; others fail loudly.
    """
    if re.search("qwen", model, re.IGNORECASE):
        # ChatML, as Qwen2.5's tokenizer renders it when a system message is given.
        return (
            "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in messages)
            + "<|im_start|>assistant\n"
        )
    raise ValueError(f'No chat template for "{model}": add it to chat_template before using an adapter on it')


def strict_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """The pydantic model as a strict JSON schema: every property required, no extras, no titles."""

    def clean(node: Any) -> Any:
        if isinstance(node, dict):
            out = {k: clean(v) for k, v in node.items() if k not in ("title", "default")}
            if out.get("type") == "object" and "properties" in out:
                out["required"] = list(out["properties"])
                out["additionalProperties"] = False
            return out
        if isinstance(node, list):
            return [clean(v) for v in node]
        return node

    return clean(schema.model_json_schema())


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


async def _call_lora(
    client: httpx.AsyncClient, model: ModelRef, messages: list[ChatMessage], temperature: float, max_tokens: int, env
) -> Completion:
    """A Workers AI model with a LoRA adapter: the native /ai/run endpoint, raw mode."""
    account, token = env.get("CLOUDFLARE_ACCOUNT_ID"), env.get("CLOUDFLARE_API_TOKEN")
    if not account or not token:
        raise GatewayError("CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN must be set", model.ref)
    body = {
        "prompt": chat_template(model.model, messages),
        "raw": True,
        "lora": model.lora,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    started = time.perf_counter()
    attempt = 0
    while True:
        attempt += 1
        try:
            res = await client.post(
                f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model.model}",
                json=body,
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.HTTPError as err:
            raise GatewayError(f"Request failed: {err}", model.ref) from err
        if res.is_success:
            break
        detail = res.text
        transient = (
            res.status_code == 429 or res.status_code >= 500 or (res.status_code == 404 and "does not exist" in detail)
        )
        if not transient or attempt >= LORA_ATTEMPTS:
            raise GatewayError(
                f"HTTP {res.status_code} after {attempt} attempt(s): {detail[:500]}", model.ref, res.status_code
            )
        await asyncio.sleep(RETRY_DELAY * 2 ** (attempt - 1))
    result = res.json().get("result") or {}
    response = result.get("response")
    text = json.dumps(response) if isinstance(response, dict | list) else (response or "")
    if not text:
        raise GatewayError("Empty completion from the adapter", model.ref, res.status_code)
    usage = result.get("usage") or {}
    return Completion(text, model, _ms(started), Usage(usage.get("prompt_tokens"), usage.get("completion_tokens")))


async def _call_chat(
    client: httpx.AsyncClient,
    model: ModelRef,
    messages: list[ChatMessage],
    temperature: float,
    max_tokens: int,
    env: Mapping[str, str],
    response_format: dict | None = None,
) -> Completion:
    if model.lora:
        return await _call_lora(client, model, messages, temperature, max_tokens, env)
    url, headers = _endpoint(model, env)
    body: dict = {"model": model.model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    if model.reasoning_effort:
        body["reasoning_effort"] = model.reasoning_effort
    use_format = response_format is not None and model.ref not in _no_response_format
    if use_format:
        body["response_format"] = response_format

    started = time.perf_counter()
    for attempt in range(1, CHAT_ATTEMPTS + 1):
        try:
            res = await client.post(url, json=body, headers=headers)
        except httpx.HTTPError as err:
            raise GatewayError(f"Request failed: {err}", model.ref) from err
        if not (res.status_code == 429 or res.status_code >= 500) or attempt == CHAT_ATTEMPTS:
            break
        await asyncio.sleep(RETRY_DELAY * 2 ** (attempt - 1))

    if not res.is_success:
        detail = res.text
        # Some models do not support structured output. Retry once without it;
        # the prompt still asks for JSON and the schema still validates.
        if use_format and res.status_code == 400 and re.search("response_format|json_schema", detail, re.IGNORECASE):
            _no_response_format.add(model.ref)
            return await _call_chat(client, model, messages, temperature, max_tokens, env)
        raise GatewayError(f"HTTP {res.status_code}: {detail[:500]}", model.ref, res.status_code)

    payload = res.json()
    choice = (payload.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    # Some models return a json_schema reply as an already-parsed object.
    content = message.get("content")
    text = json.dumps(content) if isinstance(content, dict | list) else (content or "")
    finish = choice.get("finish_reason")
    if not text:
        # Workers AI uses `reasoning` for some models and `reasoning_content` for others.
        # Reasoning text is never used as the answer: it holds drafts, not a verdict.
        reasoning = message.get("reasoning") or message.get("reasoning_content")
        why = (
            f"reasoning used the whole max_tokens budget ({max_tokens}); raise max_tokens or lower the effort (#low)"
            if finish == "length" and reasoning
            else f"finish_reason {finish or 'missing'}{', reasoning only' if reasoning else ''}"
        )
        raise GatewayError(f"Empty completion: {why}", model.ref, res.status_code)
    usage = payload.get("usage") or {}
    return Completion(
        text, model, _ms(started), Usage(usage.get("prompt_tokens"), usage.get("completion_tokens")), finish
    )


async def complete(
    model: str,
    messages: list[ChatMessage],
    *,
    temperature: float = 0,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    client: httpx.AsyncClient | None = None,
    env: Mapping[str, str] | None = None,
) -> Completion:
    env = default_env() if env is None else env
    ref = resolve_model(model, env)
    async with _client(client) as c:
        return await _call_chat(c, ref, messages, temperature, max_tokens, env)


async def complete_structured[T: BaseModel](
    model: str,
    messages: list[ChatMessage],
    schema: type[T],
    schema_name: str,
    *,
    temperature: float = 0,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    client: httpx.AsyncClient | None = None,
    env: Mapping[str, str] | None = None,
) -> Structured[T]:
    """
    A completion whose output must match `schema`. The JSON Schema is sent as
    `response_format` where the model supports it, and pydantic is the final
    check either way.
    """
    env = default_env() if env is None else env
    ref = resolve_model(model, env)
    response_format = {
        "type": "json_schema",
        "json_schema": {"name": schema_name, "schema": strict_schema(schema), "strict": True},
    }
    sent = messages
    latency, tokens_in, tokens_out = 0, 0, 0
    last_text, last_error = "", ""
    async with _client(client) as c:
        for attempt in (1, 2):
            result = await _call_chat(c, ref, sent, temperature, max_tokens, env, response_format)
            latency += result.latency_ms
            tokens_in += result.usage.input_tokens or 0
            tokens_out += result.usage.output_tokens or 0
            last_text = result.text

            candidate = extract_json(result.text)
            if candidate is not None:
                try:
                    data = schema.model_validate(candidate)
                except ValidationError as err:
                    last_error = str(err)
                else:
                    return Structured(
                        **vars(replace(result, latency_ms=latency, usage=Usage(tokens_in, tokens_out))),
                        data=data,
                        attempts=attempt,
                    )
            else:
                last_error = "The reply did not contain a JSON object."
            if result.finish_reason == "length":
                # A retry would hit the same limit; say so instead.
                raise GatewayError(
                    f"Output truncated at max_tokens ({max_tokens}) before valid JSON; raise max_tokens or lower the effort",
                    ref.ref,
                )
            sent = [
                *messages,
                {"role": "assistant", "content": result.text},
                {
                    "role": "user",
                    "content": f"Your reply was not valid. {last_error}\nReply again with only the corrected JSON object.",
                },
            ]
    raise SchemaError(f"Invalid structured output: {last_error}", ref.ref, last_text)
