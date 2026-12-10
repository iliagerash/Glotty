"""
Model registry for the gateway (§36, §45). Ported from src/lib/ai/config.ts.

A model reference is "<provider>:<model id>", e.g.
  cloudflare:@cf/meta/llama-3.3-70b-instruct-fp8-fast
  openai-compat:some-model          (any OpenAI-compatible endpoint)

A reasoning model's effort can be pinned with a "#<effort>" suffix, e.g.
  cloudflare:@cf/openai/gpt-oss-120b#low
The suffix is part of the ref, so it is recorded in versions. For tiers, set
the effort in GLOTTY_EFFORT_FAST/STRONG instead (see below).

Product code never names a model directly. It asks for a tier, and the tier
is mapped to a model reference through the environment, so routing can
change without touching product logic.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from glotty.config import env as default_env

Tier = Literal["fast", "strong"]
PROVIDERS = ("cloudflare", "openai-compat")
REASONING_EFFORTS = ("none", "low", "medium", "high")

# Cloudflare Workers AI text-generation models worth benchmarking. Checked
# 2026-10-19 (`glotty ai models`, `glotty ai ping`). Left out on purpose:
# gemma-3-12b-it (HTTP 403 for this account), eurollm-9b-it (every call fails
# "AI model does not have config"), nemotron-3-120b-a12b (HTTP 408 timeouts),
# glm-4.7-flash (reasoning consumes the budget; rejects reasoning_effort=none).
# Do not use "#none" on qwen3-30b-a3b: Workers AI then returns the answer in
# `reasoning` and leaves `content` empty.
CLOUDFLARE_CANDIDATES = [
    "cloudflare:@cf/meta/llama-3.3-70b-instruct-fp8-fast",
    "cloudflare:@cf/meta/llama-4-scout-17b-16e-instruct",
    "cloudflare:@cf/mistralai/mistral-small-3.1-24b-instruct",
    "cloudflare:@cf/qwen/qwen3-30b-a3b-fp8",
    "cloudflare:@cf/qwen/qwen3.8-27b#low",
    "cloudflare:@cf/google/gemma-4-26b-a4b-it",
    "cloudflare:@cf/openai/gpt-oss-120b#low",
    "cloudflare:@cf/openai/gpt-oss-20b#low",
    "cloudflare:@cf/deepseek-ai/deepseek-v4-flash-0731#low",
    "cloudflare:@cf/deepseek-ai/deepseek-v4-pro-0813#low",
    "cloudflare:@cf/moonshotai/kimi-k2.6#none",
    "cloudflare:@cf/zai-org/glm-5.3-flash#low",
    "cloudflare:@cf/zai-org/glm-5.3#low",
]

TIER_ENV = {"fast": "GLOTTY_MODEL_FAST", "strong": "GLOTTY_MODEL_STRONG"}
# A tier's effort has its own variable because "#" starts a comment in .env
# files, which silently drops the suffix.
TIER_EFFORT_ENV = {"fast": "GLOTTY_EFFORT_FAST", "strong": "GLOTTY_EFFORT_STRONG"}


@dataclass(frozen=True)
class ModelRef:
    provider: str
    model: str
    # The full "<provider>:<model>" string, used in versions and logs.
    ref: str
    # Sent as `reasoning_effort` when set. None means the provider default.
    reasoning_effort: str | None = None
    # A Workers AI LoRA adapter (finetune name or id) applied to the model: "<model>+<adapter>".
    lora: str | None = None


def parse_model_ref(ref: str) -> ModelRef:
    provider, sep, rest = ref.partition(":")
    if not sep or not provider:
        raise ValueError(f'Invalid model reference "{ref}": expected "<provider>:<model>"')
    if provider not in PROVIDERS:
        raise ValueError(f'Unknown provider "{provider}" in model reference "{ref}"')
    with_lora, *efforts = rest.split("#")
    if len(efforts) > 1 or (efforts and efforts[0] not in REASONING_EFFORTS):
        raise ValueError(f'Invalid reasoning effort in "{ref}": expected #{"|#".join(REASONING_EFFORTS)}')
    model, *loras = with_lora.split("+")
    if len(loras) > 1 or loras == [""]:
        raise ValueError(f'Invalid adapter in "{ref}": expected "<model>+<adapter>"')
    lora = loras[0] if loras else None
    if lora and provider != "cloudflare":
        raise ValueError(f'Adapters ("+{lora}") are only supported on cloudflare models: "{ref}"')
    return ModelRef(provider, model, ref, efforts[0] if efforts else None, lora)


def model_for_tier(tier: Tier, env: Mapping[str, str] | None = None) -> ModelRef:
    """Tiers have no built-in default: an unset variable fails loudly rather than running a model nobody chose."""
    env = default_env() if env is None else env
    key, effort_key = TIER_ENV[tier], TIER_EFFORT_ENV[tier]
    ref = env.get(key)
    if not ref:
        raise ValueError(f"{key} is not set: map the {tier} tier to a model ref (see .env.example)")
    effort = env.get(effort_key)
    if not effort:
        return parse_model_ref(ref)
    if "#" in ref:
        raise ValueError(f"{key} has an effort suffix and {effort_key} is set: use one or the other")
    if effort not in REASONING_EFFORTS:
        raise ValueError(f'Invalid {effort_key} "{effort}": expected {"|".join(REASONING_EFFORTS)}')
    # Folded into the ref so versions and reports record the effort.
    return parse_model_ref(f"{ref}#{effort}")


def resolve_model(tier_or_ref: str, env: Mapping[str, str] | None = None) -> ModelRef:
    """Accepts a tier name or an explicit model reference."""
    if tier_or_ref in TIER_ENV:
        return model_for_tier(tier_or_ref, env)  # type: ignore[arg-type]
    return parse_model_ref(tier_or_ref)
