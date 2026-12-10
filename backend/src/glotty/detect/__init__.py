"""
The evaluator's detector (Workflow v2, step 5): whether a response has a wrong
form for a concept, and which word. Each target form is swapped for its
counterpart, native-language models score both versions, and the frozen rule
(glotty.detect.rule) flags a form when every required model prefers the
counterpart by at least the concept's margin. LLMs explain and code a flagged
error; they do not decide it.
"""

import threading
from dataclasses import dataclass, field

from glotty.detect.models import MLM, Causal, ModelRef, load_scorer, pick_device
from glotty.detect.pairs import Pair, pairs_for
from glotty.detect.rule import RULE_VERSION, Rule, flagged, rule_for
from glotty.lang.concepts import concepts_for
from glotty.lang.morph import Token, annotate, text_of
from glotty.language import load_language

__all__ = ["Detection", "Detector", "FormScore", "RULE_VERSION"]


@dataclass(frozen=True)
class FormScore:
    pair: Pair
    # log P(variant) - log P(original) per model, in nats: how much a native writer prefers the counterpart.
    margins: dict[str, float]
    flagged: bool


@dataclass(frozen=True)
class Detection:
    language: str
    concept: str
    text: str
    forms: list[FormScore]
    # Target forms the conjugator could not swap: not judged.
    unswappable: int
    version: str = RULE_VERSION
    models: list[str] = field(default_factory=list)

    @property
    def incorrect(self) -> bool:
        return any(f.flagged for f in self.forms)

    @property
    def flag(self) -> FormScore | None:
        """The flagged form the rule is surest of (largest weakest margin), if any."""
        hits = [f for f in self.forms if f.flagged]
        return max(hits, key=lambda f: min(f.margins.values())) if hits else None


class Detector:
    """
    Loads each model once, on first use, and keeps it in memory. Scoring is
    serialized by a lock: one model call at a time per process.
    """

    def __init__(self, language: str = "es", device: str = "auto", dtype: str = "auto"):
        self.pack = load_language(language)
        self.concepts = concepts_for(language)
        self.device = device
        self.dtype = dtype
        self._scorers: dict[ModelRef, Causal | MLM] = {}
        self._lock = threading.Lock()

    def scorer(self, ref: ModelRef) -> Causal | MLM:
        if ref not in self._scorers:
            self._scorers[ref] = load_scorer(ref, pick_device(self.device), self.dtype)
        return self._scorers[ref]

    def load(self) -> None:
        """Loads every model the language's rules use (otherwise each loads on first use)."""
        for spec in self.pack.concepts:
            for ref in self.rule(spec.key).models:
                self.scorer(ref)

    def rule(self, concept: str) -> Rule:
        return rule_for(self.pack.code, concept)

    def score(self, rule: Rule, text: str, pairs: list[Pair]) -> list[dict[ModelRef, float]]:
        """Each pair's margin per model of the rule."""
        if not pairs:
            return []
        out: list[dict[ModelRef, float]] = [{} for _ in pairs]
        with self._lock:
            for ref in rule.models:
                original, *variants = self.scorer(ref).score([text] + [p.variant for p in pairs])
                for margins, s in zip(out, variants, strict=True):
                    margins[ref] = s - original
        return out

    def detect_tokens(self, tokens: list[Token], concept: str) -> Detection:
        rule = self.rule(concept)
        pairs, unswappable = pairs_for(tokens, self.pack.concept(concept), self.concepts[concept])
        text = text_of(tokens)
        forms = [
            FormScore(p, {m.slug: v for m, v in margins.items()}, flagged(rule, margins))
            for p, margins in zip(pairs, self.score(rule, text, pairs), strict=True)
        ]
        return Detection(self.pack.code, concept, text, forms, unswappable, models=[m.slug for m in rule.models])

    def detect(self, response: str, concept: str) -> Detection:
        [tokens] = annotate([response], self.pack.spacy_model)
        return self.detect_tokens(tokens, concept)
