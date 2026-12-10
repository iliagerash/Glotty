"""
The governance layer: the judge model that writes reference labels and codes
(what product models are measured against). Ported from
src/lib/governance/index.ts, without judge b (Gemini, dropped 2026-10-23). It
is deliberately separate from the product gateway in glotty.ai:

- the judge uses its provider's official SDK (OpenAI Responses API), not the
  provider-agnostic gateway, so it cannot silently become one of the Workers
  AI models it is judging;
- it never runs on a learner's request path, only in offline commands;
- requests are sent with store=False.

Configured by OPENAI_API_KEY, GLOTTY_GOVERNANCE_MODEL, GLOTTY_GOVERNANCE_EFFORT.

Like the gateway, there is no fallback: a failure is a raised error.
"""

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from glotty.ai.gateway import Usage, strict_schema
from glotty.config import env as default_env

EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh")


class GovernanceError(Exception):
    pass


@dataclass(frozen=True)
class GovernanceConfig:
    model: str
    effort: str | None
    # "openai:<model>[#effort]", used in label provenance and reports.
    ref: str
    api_key: str = ""


def governance_config(env: Mapping[str, str] | None = None) -> GovernanceConfig:
    """Reads the judge from the environment. No built-in default model."""
    env = default_env() if env is None else env
    key = env.get("OPENAI_API_KEY")
    if not key:
        raise GovernanceError("OPENAI_API_KEY is not set")
    model = (env.get("GLOTTY_GOVERNANCE_MODEL") or "").strip()
    if not model:
        raise GovernanceError("GLOTTY_GOVERNANCE_MODEL is not set (the judge's OpenAI model id)")
    effort = (env.get("GLOTTY_GOVERNANCE_EFFORT") or "").strip() or None
    if effort and effort not in EFFORTS:
        raise GovernanceError(f"GLOTTY_GOVERNANCE_EFFORT must be one of {', '.join(EFFORTS)}")
    return GovernanceConfig(model, effort, f"openai:{model}{f'#{effort}' if effort else ''}", key)


@dataclass
class Governed[T: BaseModel]:
    data: T
    ref: str
    response_id: str
    latency_ms: int
    usage: Usage


async def governed_json[T: BaseModel](
    *,
    name: str,
    schema: type[T],
    instructions: str,
    input: str,
    config: GovernanceConfig | None = None,
    max_output_tokens: int | None = None,
    json_schema: dict[str, Any] | None = None,
    openai: Any = None,
) -> Governed[T]:
    """
    One judge call whose answer must match `schema` (sent as a strict JSON
    schema, `json_schema` or derived from the model, and checked again here).
    `openai` is a client for tests; by default it is built from the judge's key.
    """
    from openai import AsyncOpenAI

    config = config or governance_config()
    client = openai or AsyncOpenAI(api_key=config.api_key)
    started = time.perf_counter()
    res = await client.responses.create(
        model=config.model,
        instructions=instructions,
        input=input,
        store=False,
        **({"reasoning": {"effort": config.effort}} if config.effort else {}),
        **({"max_output_tokens": max_output_tokens} if max_output_tokens else {}),
        text={
            "format": {
                "type": "json_schema",
                "name": name,
                "schema": json_schema or strict_schema(schema),
                "strict": True,
            }
        },
    )
    latency = round((time.perf_counter() - started) * 1000)
    if res.status != "completed":
        reason = (res.incomplete_details and res.incomplete_details.reason) or (res.error and res.error.message)
        raise GovernanceError(f"{config.ref} returned status {res.status} ({reason or 'no reason given'})")
    usage = Usage(res.usage.input_tokens, res.usage.output_tokens) if res.usage else Usage()
    text = res.output_text
    try:
        parsed = json.loads(text)
    except ValueError as err:
        raise GovernanceError(f"{config.ref} returned text that is not JSON: {text[:200]}") from err
    try:
        data = schema.model_validate(parsed)
    except ValidationError as err:
        raise GovernanceError(f"{config.ref} output failed validation: {err}") from err
    return Governed(data, config.ref, res.id, latency, usage)
