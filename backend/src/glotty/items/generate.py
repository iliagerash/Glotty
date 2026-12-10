"""
Item generation (step 3), offline: the strong model drafts items per taxonomy
code, and code and an independent judge decide which are kept. An item that
fails any check is discarded with its reason, never patched (§22, the plan's
"Validation at generation time"):

1. structure: one blank, a one-word answer, a code of the concept;
2. morphology (spaCy): the answer in the blank is a target form of the
   concept (for a verb, the given infinitive, finite and indicative); the
   distractor is made by code, not by the model: the other word (por <-> para)
   or the same verb in the other aspect (glotty.lang.swap), and swapping it
   back must give the answer;
3. the judge (governance, another model family), shown the passage and both
   options without the key, must pick the keyed answer, find the passage
   natural, and name the same code.

The detector is not a check: it is measured on the kept items
(glotty.items.measure), and filtering by it would make that measurement
circular.
"""

import asyncio
import json
import math
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace

from pydantic import BaseModel, ConfigDict

from glotty.ai.config import resolve_model
from glotty.ai.gateway import ChatMessage, complete_structured
from glotty.config import settings
from glotty.explain import prompt_hash
from glotty.gold.store import append_jsonl
from glotty.governance import GovernanceConfig, governance_config, governed_json
from glotty.items import (
    BLANK,
    Distractor,
    Format,
    Item,
    append_items,
    fill,
    item_id,
    normalize_space,
    passage,
    read_item_file,
    rejected_file,
    token_at,
)
from glotty.lang.concepts import concepts_for
from glotty.lang.morph import Token, annotate, fold
from glotty.lang.swap import swap_form
from glotty.language import LanguagePack, concept_taxonomy, load_language
from glotty.taxonomy import render_codes

DRAFT_PROMPT, CHECK_PROMPT = "items/draft-v1", "items/check-v1"
LEVEL = "B1"
# One per drafting call, in turn, so batches for the same code differ.
TOPICS = [
    "a trip", "childhood", "a first job", "a party", "the weather", "a meal out", "school", "a match",
    "a film", "moving house", "a family visit", "a hospital visit", "a lost item", "a wedding",
    "a concert", "shopping", "a neighbour", "a holiday by the sea", "an exam", "a pet", "a long drive",
    "a power cut", "a birthday", "studying abroad", "a hike", "a job interview", "a storm", "a museum",
]  # fmt: skip


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    context: str
    sentence: str
    answer: str
    lemma: str
    distractor_code: str
    rationale: str


class Drafts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[Draft]


class ItemCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str
    diagnosis_code: str
    natural: bool
    reason: str


def formats_for(pack: LanguagePack, concept: str) -> list[Format]:
    """A verb can be typed from its infinitive; por/para only makes sense as a choice."""
    return ["choice", "cloze"] if pack.concept(concept).detector == "feature-swap" else ["choice"]


def _template(prompt_id: str, pack: LanguagePack, concept: str) -> str:
    spec = pack.concept(concept)
    lemma = "the infinitive of the verb in the blank." if spec.detector == "feature-swap" else 'an empty string ("").'
    text = (settings().prompts_dir / f"{prompt_id}.md").read_text(encoding="utf-8")
    return (
        text.replace("{{LANGUAGE}}", pack.name)
        .replace("{{LEVEL}}", LEVEL)
        .replace("{{CONCEPT}}", spec.name.lower())
        .replace("{{LEMMA}}", lemma)
        .replace("{{GUIDANCE}}", spec.item_guidance or "")
        .replace("{{CODES}}", render_codes(concept_taxonomy(pack, concept)))
        .strip()
    )


def draft_prompt(pack: LanguagePack, concept: str) -> str:
    return _template(DRAFT_PROMPT, pack, concept)


def check_prompt(pack: LanguagePack, concept: str) -> str:
    return _template(CHECK_PROMPT, pack, concept)


@dataclass
class Rejection:
    draft: Draft
    stage: str
    reason: str
    judge: dict | None = None


def validate(
    draft: Draft, pack: LanguagePack, concept: str, analyze: Callable[[list[str]], list[list[Token]]]
) -> dict | Rejection:
    """
    Structure and morphology. Returns the cleaned passage and its key
    ({context, sentence, answers, distractors, values, lemma, morphology}), or
    why the draft fails.
    `analyze` annotates texts (spaCy).
    """
    spec = pack.concept(concept)
    target = concepts_for(pack.code)[concept]
    codes = {t.code for t in concept_taxonomy(pack, concept)}
    context, sentence, answer = normalize_space(draft.context), normalize_space(draft.sentence), draft.answer.strip()

    def fail(reason: str) -> Rejection:
        return Rejection(draft, "structure", reason)

    if sentence.count(BLANK) != 1 or BLANK in context:
        return fail("the sentence needs exactly one blank, the context none")
    if not answer or " " in answer:
        return fail("the answer is not one word")
    if draft.distractor_code not in codes:
        return fail(f"{draft.distractor_code} is not a code of {concept}")
    offset = (len(context) + 1 if context else 0) + sentence.index(BLANK)

    def at_blank(form: str, tokens: list[Token]) -> Token | None:
        i = token_at(tokens, passage(context, fill(sentence, form)), offset)
        return tokens[i] if i is not None else None

    [tokens] = analyze([passage(context, fill(sentence, answer))])
    t = at_blank(answer, tokens)
    if t is None or t.text != answer:
        return Rejection(draft, "morphology", "the answer is not one token in the passage")
    if not target.is_target(t):
        return Rejection(draft, "morphology", f"{answer} is not a target form of {concept} ({t.pos} {t.feats})")
    if spec.detector == "feature-swap":
        lemma = draft.lemma.strip()
        if fold(t.lemma) != fold(lemma):
            return Rejection(draft, "morphology", f"{answer} is read as a form of {t.lemma}, not {lemma}")
        value = t.feats.get(spec.feature)
        if any(x is not t and fold(x.lemma) == fold(lemma) and x.feats.get(spec.feature) == value for x in tokens):
            return Rejection(draft, "structure", f"the passage gives the answer away: {lemma} in the same tense")
        # spaCy's lemma can differ in an accent (ír for íbamos); conjugate the given infinitive.
        t = replace(t, lemma=lemma)
    other = swap_form(spec, t)
    if not other:
        return Rejection(draft, "morphology", f"no counterpart for {answer}")
    [other_tokens] = analyze([passage(context, fill(sentence, other))])
    o = at_blank(other, other_tokens)
    if o is None or not target.is_target(o):
        return Rejection(draft, "morphology", f"{other} is not read as a target form in the blank")
    # False when spaCy reads the distractor as another verb (fue as ser, not ir): the live detector
    # would then swap it to another form, so measure.py's number for that item is the pair's, not the detector's.
    round_trip = (swap_form(spec, o) or "").lower() == answer.lower()
    values = {}
    if spec.detector == "feature-swap":
        values = {answer: t.feats.get(spec.feature, ""), other: o.feats.get(spec.feature, "")}
        if values[answer] == values[other]:
            return Rejection(draft, "morphology", f"{answer} and {other} have the same {spec.feature}")
    key = {
        "context": context,
        "sentence": sentence,
        "answers": [answer],
        "distractors": [Distractor(form=other, code=draft.distractor_code)],
        "values": values,
        "lemma": t.lemma if spec.detector == "feature-swap" else None,
        "morphology": {"answer": f"{t.pos} {t.feats}", "distractor": f"{o.pos} {o.feats}", "round_trip": round_trip},
    }
    return key


def check_input(context: str, sentence: str, options: list[str]) -> str:
    return json.dumps({"passage": passage(context, sentence), "options": options}, ensure_ascii=False)


def judge_agrees(check: ItemCheck, answer: str, code: str) -> str | None:
    """Why the judge's check rejects the item, or None when it agrees."""
    if not check.natural:
        return "the judge finds the passage unnatural"
    if check.answer.strip().lower() != answer.lower():
        return f"the judge answers {check.answer}"
    if check.diagnosis_code != code:
        return f"the judge codes the wrong option {check.diagnosis_code}, not {code}"
    return None


def _seen(items: list[Item]) -> set[str]:
    return {fold(normalize_space(f"{i.context} {i.sentence}")) for i in items}


async def generate(
    language: str = "es",
    concept: str = "pret_imp",
    per_code: int = 10,
    batch: int = 5,
    model: str = "strong",
    concurrency: int = 4,
    codes: list[str] | None = None,
    judge: GovernanceConfig | None = None,
) -> dict[str, int]:
    """
    Tops every code of the concept up to `per_code` kept items: drafts about
    1.5x what is missing, validates, appends the kept items to
    data/items/<lang>/<concept>.jsonl and the rest, with the reason, to
    rejected-<concept>.jsonl. Re-run to top up. Returns counts by outcome.
    """
    from glotty.progress import progress

    pack = load_language(language)
    judge = judge or governance_config()
    ref = resolve_model(model)
    taxonomy = [t.code for t in concept_taxonomy(pack, concept)]
    wanted = codes or taxonomy
    existing = read_item_file(language, concept)
    have = Counter(i.code for i in existing)
    seen = _seen(existing)
    system = draft_prompt(pack, concept)
    checker = check_prompt(pack, concept)
    version = f"{DRAFT_PROMPT}+{prompt_hash(system)}@{ref.ref}"

    calls: list[tuple[str, int, int]] = []  # (code, count, call number)
    for code in wanted:
        missing = per_code - have[code]
        if missing <= 0:
            continue
        drafts = math.ceil(missing * 1.5)
        for k in range(math.ceil(drafts / batch)):
            calls.append((code, min(batch, drafts - k * batch), len(calls)))
    print(
        f"{concept}: {len(existing)} items kept so far; drafting with {ref.ref} in {len(calls)} calls, "
        f"judge {judge.ref}."
    )
    if not calls:
        return {}

    gate = asyncio.Semaphore(concurrency)
    counts: Counter[str] = Counter()

    async def draft(code: str, count: int, n: int) -> list[Draft]:
        avoid = [i.sentence for i in existing if i.code == code][-30:]
        topics = [TOPICS[(n * batch + j) % len(TOPICS)] for j in range(count)]
        user = json.dumps({"code": code, "count": count, "topics": topics, "avoid": avoid}, ensure_ascii=False)
        messages: list[ChatMessage] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        result = await complete_structured(ref.ref, messages, Drafts, "items", temperature=0.9, max_tokens=8192)
        return result.data.items

    bar = progress(len(calls), "drafting calls")
    drafted: list[Draft] = []

    async def one_call(code: str, count: int, n: int) -> None:
        async with gate:
            try:
                drafted.extend(await draft(code, count, n))
                bar.tick()
            except Exception as err:  # noqa: BLE001 - reported per call, the run goes on
                print(f"\n  {code}: {str(err)[:200]}")
                counts["failed calls"] += 1
                bar.tick(False)

    await asyncio.gather(*(one_call(*c) for c in calls))
    bar.done()

    rejected: list[Rejection] = []
    candidates: list[tuple[Draft, dict]] = []

    def analyze(texts: list[str]) -> list[list[Token]]:
        return annotate(texts, pack.spacy_model)

    for d in drafted:
        result = validate(d, pack, concept, analyze)
        if isinstance(result, Rejection):
            rejected.append(result)
            continue
        key = result
        signature = fold(normalize_space(f"{key['context']} {key['sentence']}"))
        if signature in seen:
            rejected.append(Rejection(d, "structure", "a duplicate passage"))
            continue
        seen.add(signature)
        candidates.append((d, key))

    bar = progress(len(candidates), "judged")
    kept: list[Item] = []

    async def judge_one(d: Draft, key: dict) -> None:
        async with gate:
            answer = key["answers"][0]
            options = sorted([answer, key["distractors"][0].form], key=str.lower)
            try:
                result = await governed_json(
                    name="item_check",
                    schema=ItemCheck,
                    instructions=checker,
                    input=check_input(key["context"], key["sentence"], options),
                    config=judge,
                )
            except Exception as err:  # noqa: BLE001
                print(f"\n  judge: {str(err)[:200]}")
                counts["failed judge calls"] += 1
                bar.tick(False)
                return
            why = judge_agrees(result.data, answer, d.distractor_code)
            if why:
                rejected.append(Rejection(d, "judge", why, result.data.model_dump()))
            else:
                kept.append(
                    Item(
                        id=item_id(language, concept, key["context"], key["sentence"], answer),
                        language=language,
                        concept=concept,
                        level=LEVEL,
                        formats=formats_for(pack, concept),
                        code=d.distractor_code,
                        context=key["context"],
                        sentence=key["sentence"],
                        lemma=key["lemma"],
                        answers=key["answers"],
                        distractors=key["distractors"],
                        values=key["values"],
                        generator_version=version,
                        validation={
                            "morphology": key["morphology"],
                            "judge": judge.ref,
                            "judge_check": f"{CHECK_PROMPT}+{prompt_hash(checker)}",
                            "judge_reason": result.data.reason,
                            "rationale": d.rationale,
                        },
                    )
                )
            bar.tick()

    await asyncio.gather(*(judge_one(d, k) for d, k in candidates))
    bar.done()

    append_items(language, concept, sorted(kept, key=lambda i: (i.code, i.id)))
    append_jsonl(
        rejected_file(language, concept),
        [{"stage": r.stage, "reason": r.reason, "draft": r.draft.model_dump(), "judge": r.judge, "generator": version}
         for r in rejected],
    )  # fmt: skip
    counts["drafted"] = len(drafted)
    counts["kept"] = len(kept)
    for r in rejected:
        counts[f"rejected: {r.stage}"] += 1
    total = Counter(i.code for i in existing + kept)
    print("Kept per code: " + ", ".join(f"{c} {total[c]}" for c in taxonomy))
    return dict(counts)
