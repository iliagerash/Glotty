"""
A learner corpus with native corrections, behind one interface (Workflow v2),
so anchor sets and training pools come from any corpus and any target language
the same way. Each adapter maps its corpus to CorpusEssay.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from glotty.lang.morph import Token


@dataclass
class CorpusEssay:
    # Unique within the corpus.
    id: str
    student: str
    # The learner's first languages as ISO 639-1 codes ("en"); a lower-cased name when there is no code.
    l1: list[str]
    # CEFR level (A1-C2) where the corpus allows one, "heritage" for heritage speakers, otherwise None.
    level: str | None
    # The task prompt, in the target language.
    prompt: str
    essay: list[Token]
    # One or more native corrections of the same essay.
    corrections: list[list[Token]]
    # Corpus-specific details kept for reference (course, term, topic).
    meta: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Corpus:
    key: str
    # Display name, also the prefix of gold items' origin.
    name: str
    # Target language code (data/languages/<code>).
    language: str
    read_essays: Callable[[], list[CorpusEssay]]
    # Where a gold item came from, e.g. "COWS-L2H student 123, essay 123-famous-F17 (SPA 21)".
    origin: Callable[[CorpusEssay], str]
    # Builds the corpus's input and annotation files under data/morph from its source (a path) with a spaCy model.
    prepare: Callable[[Path, str], None]
