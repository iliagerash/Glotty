"""
Reference data into the database (replaces src/db/seed.ts): every language
pack's approved taxonomy codes, the concept graph (data/graph/mvp_graph.json)
and the practice items (data/items). Idempotent: codes, concepts and items are
upserted, edges replaced wholesale (they have no natural key). An item no
longer in the files is retired, not deleted: events refer to it.
"""

import json

from sqlalchemy import delete, func, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from glotty.config import settings
from glotty.items import read_item_file
from glotty.language import concept_taxonomy, load_language
from glotty.models import Concept, ConceptEdge, Item, TaxonomyCode


def _upsert(session: Session, model, rows: list[dict], key: str) -> None:
    if not rows:
        return
    stmt = insert(model).values(rows)
    session.execute(
        stmt.on_conflict_do_update(index_elements=[key], set_={c: stmt.excluded[c] for c in rows[0] if c != key})
    )


def seed(session: Session) -> dict[str, int]:
    data = settings().data_dir
    codes, items = [], []
    for folder in sorted(p for p in (data / "languages").iterdir() if (p / "language.json").exists()):
        pack = load_language(folder.name)
        for spec in pack.concepts:
            for i in read_item_file(pack.code, spec.key):
                items.append({
                    "id": i.id, "language": i.language, "concept": i.concept, "concept_id": spec.cluster,
                    "level": i.level, "formats": list(i.formats), "code": i.code,
                    "content": {"context": i.context, "sentence": i.sentence, "lemma": i.lemma},
                    "answer_key": {"answers": i.answers, "distractors": [d.model_dump() for d in i.distractors],
                                   "values": i.values},
                    "generator_version": i.generator_version, "validation": i.validation, "retired_at": None,
                })  # fmt: skip
        for spec in pack.concepts:
            for t in concept_taxonomy(pack, spec.key):
                codes.append({
                    "code": t.code, "version": pack.taxonomy, "name": t.name, "domain": t.domain,
                    "definition": t.definition, "positive_examples": t.positive_examples,
                    "negative_examples": t.negative_examples, "distinguishing_probe": t.distinguishing_probe,
                    "intervention_family": t.intervention_family,
                })  # fmt: skip
    _upsert(session, TaxonomyCode, codes, "code")

    graph = json.loads((data / "graph" / "mvp_graph.json").read_text(encoding="utf-8"))
    concepts = [{k: c.get(k) for k in ("id", "name", "domain", "cefr_level", "description")} for c in graph["concepts"]]
    _upsert(session, Concept, concepts, "id")
    session.execute(delete(ConceptEdge))
    edges = [{"source": e["source"], "target": e["target"], "edge_type": e["type"]} for e in graph["edges"]]
    if edges:
        session.execute(insert(ConceptEdge).values(edges))
    _upsert(session, Item, items, "id")
    retired = session.execute(
        update(Item)
        .where(Item.id.not_in([i["id"] for i in items]), Item.retired_at.is_(None))
        .values(retired_at=func.now())
    ).rowcount
    return {
        "taxonomy codes": len(codes), "concepts": len(concepts), "edges": len(edges),
        "items": len(items), "items retired": retired,
    }  # fmt: skip
