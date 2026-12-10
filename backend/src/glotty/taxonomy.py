"""Diagnosis codes (taxonomy): one JSON list per concept and version under data/taxonomy/<lang>/."""

from pydantic import BaseModel, ConfigDict


class TaxonomyCode(BaseModel):
    model_config = ConfigDict(extra="allow")

    code: str
    name: str
    domain: str
    definition: str
    positive_examples: list[str]
    negative_examples: list[str]
    distinguishing_probe: str
    intervention_family: str


def render_codes(codes: list[TaxonomyCode]) -> str:
    """Codes as a model reads them: name, definition, examples and look-alikes."""
    blocks = []
    for t in codes:
        lines = [f"### {t.code}: {t.name} ({t.domain})", t.definition]
        if t.positive_examples:
            lines.append(f"Is this code: {' | '.join(t.positive_examples)}")
        if t.negative_examples:
            lines.append(f"Is NOT this code: {' | '.join(t.negative_examples)}")
        blocks.append("\n".join(line for line in lines if line))
    return "\n\n".join(blocks)
