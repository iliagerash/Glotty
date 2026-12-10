"""
A target language as data (Workflow v2): data/languages/<code>/language.json.
Adding a language or a concept is a new pack or a new spec, not new code, as
long as the concept fits a generic detector (glotty.lang.concepts).
"""

import json
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from glotty.config import settings
from glotty.taxonomy import TaxonomyCode


class _Spec(BaseModel):
    key: str
    cluster: str
    name: str
    # Prefix of the concept's taxonomy codes, e.g. "ASP" for ASP.01.
    code_prefix: str
    # Concept-specific rules for judging whether a corrector's change fixed a clear error (errors-verify).
    verify_guidance: str | None = None
    # Concept-specific rules for drafting practice items (glotty.items.generate).
    item_guidance: str | None = None


class FeatureSwapSpec(_Spec):
    """Same lemma, one feature changed between two values (e.g. Tense Past <-> Imp)."""

    detector: Literal["feature-swap"]
    pos: list[str]
    # Features every target token must have (e.g. VerbForm=Fin, Mood=Ind).
    require: dict[str, str] = Field(default_factory=dict)
    feature: str
    values: tuple[str, str]


class WordSwapSpec(_Spec):
    """One word of a set replaced by another of the same set (e.g. por <-> para)."""

    detector: Literal["word-swap"]
    words: list[str]
    # Parts of speech that are never targets (e.g. "para" as a form of parar).
    exclude_pos: list[str] = Field(default_factory=list)


ConceptSpec = Annotated[FeatureSwapSpec | WordSwapSpec, Field(discriminator="detector")]


class LanguagePack(BaseModel):
    code: str
    name: str
    # spaCy model for morphology (glotty.lang.morph).
    spacy_model: str
    # Approved taxonomy version: data/taxonomy/<code>/<taxonomy>-<concept key>.json.
    taxonomy: str
    concepts: list[ConceptSpec]

    def concept(self, key: str) -> FeatureSwapSpec | WordSwapSpec:
        for spec in self.concepts:
            if spec.key == key:
                return spec
        raise KeyError(f'No concept "{key}" in language {self.code}')


def load_language(code: str) -> LanguagePack:
    file = settings().data_dir / "languages" / code / "language.json"
    if not file.is_file():
        raise FileNotFoundError(f'No language pack for "{code}" ({file})')
    return LanguagePack.model_validate_json(file.read_text(encoding="utf-8"))


def concept_taxonomy(pack: LanguagePack, key: str) -> list[TaxonomyCode]:
    """A concept's codes in the pack's approved taxonomy version."""
    file = settings().data_dir / "taxonomy" / pack.code / f"{pack.taxonomy}-{key}.json"
    if not file.is_file():
        raise FileNotFoundError(f"No {pack.taxonomy} taxonomy for {pack.code}/{key} ({file})")
    return [TaxonomyCode.model_validate(t) for t in json.loads(file.read_text(encoding="utf-8"))]
