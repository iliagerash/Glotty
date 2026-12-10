"""
Pure metric functions for the evaluator acceptance gates (§25) and
inter-annotator agreement (§24). No I/O, so they are easy to test.
"""

import math
from dataclasses import dataclass
from typing import Literal

Evaluation = Literal["correct", "incorrect", "uncertain", "not_applicable"]


@dataclass(frozen=True)
class Label:
    evaluation: str
    diagnosis_code: str | None = None


@dataclass(frozen=True)
class Adjudication(Label):
    """An adjudicator's decision. `contested` means no rule settles the item: it has no gold label."""

    contested: bool = False


GoldStatus = Literal["single", "agreed", "adjudicated", "disagreed", "contested", "unlabeled"]


def resolve_gold(labels: list[Label], adjudication: Adjudication | None = None) -> tuple[Label | None, GoldStatus]:
    """
    Resolves the gold label for one item from its annotations. Disagreements
    without an adjudication have no gold label and are left out of evaluator
    metrics: they are a rubric problem, not an evaluator one.
    """
    if adjudication and adjudication.contested:
        return None, "contested"
    if adjudication:
        return adjudication, "adjudicated"
    if not labels:
        return None, "unlabeled"
    if len(labels) == 1:
        return labels[0], "single"
    first, *rest = labels
    agree = all(lab.evaluation == first.evaluation and lab.diagnosis_code == first.diagnosis_code for lab in rest)
    return (first, "agreed") if agree else (None, "disagreed")


def same_label(a: Label, b: Label) -> bool:
    """Same evaluation, and the same code when both say incorrect."""
    return a.evaluation == b.evaluation and (a.evaluation != "incorrect" or a.diagnosis_code == b.diagnosis_code)


def combine_runs(runs: list[Label]) -> tuple[Label, bool]:
    """
    Combines repeated labelling runs of one item by the same model judge. Runs
    that agree give that label (split False). Runs that split mean a careful
    reader can go either way, so the item becomes "uncertain": the evaluator
    should then abstain rather than decide, and an "incorrect" verdict counts as
    a false accusation.
    """
    if not runs:
        raise ValueError("combine_runs needs at least one run")
    first, *rest = runs
    if all(same_label(first, r) for r in rest):
        return Label(first.evaluation, first.diagnosis_code), False
    return Label("uncertain", None), True


def combine_judges(pair: tuple[Label, Label]) -> tuple[Label, bool, bool]:
    """
    Combines the two governance judges' labels: (label, split, code_split). Like
    combine_runs, except that when both say incorrect and only the code differs,
    the item stays incorrect with no code: they agree it is an error. It counts
    for the evaluation gates and is left out of diagnosis scoring.
    """
    a, b = pair
    if a.evaluation == "incorrect" and b.evaluation == "incorrect" and a.diagnosis_code != b.diagnosis_code:
        return Label("incorrect", None), False, True
    label, split = combine_runs([a, b])
    return label, split, False


ConsensusStatus = Literal["agreed", "adjudicated", "disputed", "contested", "unlabeled"]


def resolve_consensus(
    human: Label | None, model: Label | None, adjudication: Adjudication | None = None
) -> tuple[Label | None, ConsensusStatus]:
    """
    Gold from a human label checked against an independent model label set, for
    use while only one human annotator is available. Agreement makes the label
    gold; a disagreement needs an adjudication, and stays out of gold until it
    has one. An adjudication always wins.
    """
    if adjudication and adjudication.contested:
        return None, "contested"
    if adjudication:
        return adjudication, "adjudicated"
    if not human or not model:
        return None, "unlabeled"
    return (human, "agreed") if same_label(human, model) else (None, "disputed")


@dataclass(frozen=True)
class ScoredRow:
    gold: Label
    # None when the evaluator call failed.
    pred: Label | None


@dataclass(frozen=True)
class EvaluatorMetrics:
    n: int
    failures: int
    # Items where gold says the response exercises a target cluster.
    applicable: int
    binary_accuracy: float | None
    binary_n: int
    precision_incorrect: float | None
    recall_incorrect: float | None
    predicted_incorrect: int
    false_accusations: int
    # Predicted "not_applicable" where gold says the response is applicable.
    wrong_not_applicable: int
    diagnosis_top1: float | None
    diagnosis_n: int
    uncertain_rate: float | None


def _ratio(a: int, b: int) -> float | None:
    return None if b == 0 else a / b


def evaluator_metrics(rows: list[ScoredRow]) -> EvaluatorMetrics:
    ok = [r for r in rows if r.pred is not None]
    applicable = [r for r in ok if r.gold.evaluation != "not_applicable"]

    def decided(e: str) -> bool:
        return e in ("correct", "incorrect")

    # A "not_applicable" verdict on a decided item is a miss, not an abstention:
    # otherwise a model could skip hard items and raise its accuracy.
    binary = [
        r
        for r in ok
        if decided(r.gold.evaluation) and (decided(r.pred.evaluation) or r.pred.evaluation == "not_applicable")
    ]
    binary_hits = sum(r.gold.evaluation == r.pred.evaluation for r in binary)

    # Every predicted "incorrect" counts against precision unless gold agrees,
    # including gold "uncertain" and "not_applicable": all are false accusations.
    pred_incorrect = [r for r in ok if r.pred.evaluation == "incorrect"]
    true_positives = sum(r.gold.evaluation == "incorrect" for r in pred_incorrect)
    gold_incorrect = sum(r.gold.evaluation == "incorrect" for r in ok)

    # Gold "incorrect" with no code (the judges split on the code) is left out.
    diag = [
        r
        for r in ok
        if r.gold.evaluation == "incorrect" and r.gold.diagnosis_code is not None and r.pred.evaluation == "incorrect"
    ]
    diag_hits = sum(r.gold.diagnosis_code == r.pred.diagnosis_code for r in diag)

    return EvaluatorMetrics(
        n=len(rows),
        failures=len(rows) - len(ok),
        applicable=len(applicable),
        binary_accuracy=_ratio(binary_hits, len(binary)),
        binary_n=len(binary),
        precision_incorrect=_ratio(true_positives, len(pred_incorrect)),
        recall_incorrect=_ratio(true_positives, gold_incorrect),
        predicted_incorrect=len(pred_incorrect),
        false_accusations=len(pred_incorrect) - true_positives,
        wrong_not_applicable=sum(r.pred.evaluation == "not_applicable" for r in applicable),
        diagnosis_top1=_ratio(diag_hits, len(diag)),
        diagnosis_n=len(diag),
        uncertain_rate=_ratio(sum(r.pred.evaluation == "uncertain" for r in applicable), len(applicable)),
    )


@dataclass(frozen=True)
class GateResult:
    metric: str
    value: float | None
    threshold: str
    # None when there is not enough data to decide.
    passed: bool | None


def evaluator_gates(m: EvaluatorMetrics) -> list[GateResult]:
    """§25 gates."""

    def gate(metric: str, value: float | None, threshold: str, ok) -> GateResult:
        return GateResult(metric, value, threshold, None if value is None else ok(value))

    return [
        gate("Binary accuracy", m.binary_accuracy, "≥ 0.90", lambda v: v >= 0.9),
        gate("Precision on INCORRECT", m.precision_incorrect, "≥ 0.95", lambda v: v >= 0.95),
        gate("Diagnosis top-1 given INCORRECT", m.diagnosis_top1, "≥ 0.65", lambda v: v >= 0.65),
        gate("UNCERTAIN rate", m.uncertain_rate, "≤ 0.15", lambda v: v <= 0.15),
    ]


def cohens_kappa(a: list[str], b: list[str]) -> float | None:
    """Cohen's kappa for two annotators over the same items."""
    if len(a) != len(b):
        raise ValueError("Label lists must be the same length")
    n = len(a)
    if n == 0:
        return None
    po = sum(x == y for x, y in zip(a, b, strict=True)) / n
    pe = sum((a.count(c) / n) * (b.count(c) / n) for c in set(a) | set(b))
    if pe == 1:
        return 1.0
    return (po - pe) / (1 - pe)


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, math.ceil(p / 100 * len(ordered)) - 1)
    return ordered[max(0, idx)]
