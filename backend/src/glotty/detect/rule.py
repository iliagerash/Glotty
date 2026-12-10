"""
The frozen minimal-pair rule (decided 2026-10-23 on the dev anchors, before
any held-out run; tools/lm-score/apply_rule.py): which models must agree, and
the margin each concept needs before a form is flagged. Held-out (reported
once): por_para 14/20 errors caught, pret_imp 9/34, no false accusations.

Do not change a threshold or a model without a new version and a new
dev/held-out measurement (§24).
"""

from dataclasses import dataclass

from glotty.detect.models import ModelRef

RULE_VERSION = "lm-rule/v1"

QWEN = ModelRef("causal", "Qwen/Qwen2.5-1.5B", "8faed761d45a263340a0528343f099c05c9a4323")
BETO = ModelRef("mlm", "dccuchile/bert-base-spanish-wwm-cased", "c4d86612f51b4f46759c8390d1798c2febe71b93")


@dataclass(frozen=True)
class Rule:
    # Every model's margin for a word must reach the threshold (nats) for the word to be flagged.
    models: tuple[ModelRef, ...]
    threshold: float


# By language, then concept. Dev (2026-10-23): por_para 21/25 caught, 0 false accusations; pret_imp 11/35, 0.
RULES: dict[str, dict[str, Rule]] = {
    "es": {
        "por_para": Rule((BETO,), 2.5),
        "pret_imp": Rule((QWEN, BETO), 3.75),
    }
}


def rule_for(language: str, concept: str) -> Rule:
    try:
        return RULES[language][concept]
    except KeyError:
        raise KeyError(f"No detector rule for {language}/{concept}") from None


def flagged(rule: Rule, margins: dict[ModelRef, float]) -> bool:
    return all(margins[m] >= rule.threshold for m in rule.models)


def strength(rule: Rule, margins: dict[ModelRef, float]) -> float:
    """How far past the threshold the weakest model is: the margin the rule decides on."""
    return min(margins[m] for m in rule.models)
