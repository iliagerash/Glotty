import hashlib
import math

import pytest

from glotty.gold.metrics import (
    Adjudication,
    Label,
    ScoredRow,
    cohens_kappa,
    combine_judges,
    combine_runs,
    evaluator_gates,
    evaluator_metrics,
    percentile,
    resolve_consensus,
    resolve_gold,
)
from glotty.gold.store import dumps, item_id_for, normalize_response, split_of


def L(evaluation: str, code: str | None = None) -> Label:  # noqa: N802
    return Label(evaluation, code)


# store ------------------------------------------------------------------------


def test_split_of_puts_judge_b_items_and_learner_text_in_heldout():
    assert split_of({"source": "llm_synthetic", "origin": "google:gemini-3.8-flash#medium for PI.01"}) == "heldout"
    assert split_of({"source": "learner"}) == "heldout"
    assert split_of({"source": "llm_synthetic", "origin": "openai:gpt-6-luna#medium for PI.01"}) == "dev"
    assert split_of({"source": "legacy_synthetic", "origin": "legacy gold_set"}) == "dev"
    assert split_of({"source": "hand_written"}) == "dev"
    assert split_of({"source": "learner", "split": "dev"}) == "dev"


def test_item_id_for_ignores_case_and_whitespace_differences():
    assert item_id_for("syn", "Fui  a la playa.") == item_id_for("syn", "fui a la playa.")
    assert item_id_for("syn", "Fui a la playa.") != item_id_for("syn", "Iba a la playa.")
    # The same ids the TypeScript pipeline gave (sha256 of the normalized response).
    expected = "syn-" + hashlib.sha256(b"fui a la playa.").hexdigest()[:10]
    assert item_id_for("syn", "Fui a la playa.") == expected
    assert normalize_response("\ufeff Hola  mundo ") == "hola mundo"


def test_dumps_writes_json_like_javascript():
    assert dumps({"a": "año «x»", "b": None, "c": [1, 2]}) == '{"a":"año «x»","b":null,"c":[1,2]}'


# metrics ----------------------------------------------------------------------


def test_resolve_gold_single_agreed_disagreed_adjudicated():
    assert resolve_gold([])[1] == "unlabeled"
    assert resolve_gold([L("correct")])[1] == "single"
    assert resolve_gold([L("incorrect", "PI.01"), L("incorrect", "PI.01")])[1] == "agreed"
    label, status = resolve_gold([L("incorrect", "PI.01"), L("incorrect", "PI.06")])
    assert (label, status) == (None, "disagreed")
    assert resolve_gold([L("correct"), L("incorrect", "PI.01")], Adjudication("correct"))[1] == "adjudicated"
    label, status = resolve_gold([L("correct"), L("incorrect", "PI.01")], Adjudication("uncertain", contested=True))
    assert (label, status) == (None, "contested")


def test_resolve_consensus_agreement_is_gold_disagreement_waits_for_adjudication():
    assert resolve_consensus(L("correct"), L("correct"))[1] == "agreed"
    assert resolve_consensus(L("incorrect", "PI.04"), L("incorrect", "PI.04"))[1] == "agreed"
    # Same verdict, different code: the diagnosis is disputed.
    assert resolve_consensus(L("incorrect", "PI.03"), L("incorrect", "PI.04")) == (None, "disputed")
    assert resolve_consensus(L("correct"), L("incorrect", "PP.05"))[1] == "disputed"
    label, status = resolve_consensus(L("correct"), L("incorrect", "PP.05"), Adjudication("incorrect", "PP.05"))
    assert (status, label.diagnosis_code) == ("adjudicated", "PP.05")
    contested = Adjudication("uncertain", contested=True)
    assert resolve_consensus(L("correct"), L("incorrect", "PP.05"), contested)[1] == "contested"
    assert resolve_consensus(None, L("correct"))[1] == "unlabeled"
    assert resolve_consensus(L("correct"), None)[1] == "unlabeled"


def test_evaluator_metrics_counts_false_accusations_against_precision():
    m = evaluator_metrics(
        [
            ScoredRow(L("incorrect", "PI.01"), L("incorrect", "PI.01")),
            ScoredRow(L("incorrect", "PI.01"), L("incorrect", "PI.06")),
            ScoredRow(L("correct"), L("incorrect", "PI.01")),  # false accusation
            ScoredRow(L("uncertain"), L("incorrect", "PP.01")),  # also a false accusation
            ScoredRow(L("correct"), L("correct")),
            ScoredRow(L("correct"), L("uncertain")),
            ScoredRow(L("not_applicable"), L("not_applicable")),
            ScoredRow(L("correct"), L("not_applicable")),  # a miss, not an abstention
            ScoredRow(L("correct"), None),  # API failure
        ]
    )
    assert m.n == 9
    assert m.failures == 1
    assert m.precision_incorrect == 2 / 4
    assert m.false_accusations == 2
    assert m.recall_incorrect == 1
    assert m.diagnosis_top1 == 1 / 2
    assert m.binary_n == 5
    assert m.binary_accuracy == 3 / 5
    assert m.wrong_not_applicable == 1
    assert m.uncertain_rate == 1 / 7


def test_gates_report_none_when_there_is_no_data():
    assert all(g.passed is None for g in evaluator_gates(evaluator_metrics([])))


def test_cohens_kappa():
    assert cohens_kappa(["a", "b", "a", "b"], ["a", "b", "a", "b"]) == 1
    assert cohens_kappa([], []) is None
    # Classic example: po = 0.7, pe = 0.5 -> kappa 0.4
    a = ["y", "y", "y", "y", "y", "n", "n", "n", "n", "n"]
    b = ["y", "y", "y", "y", "n", "n", "n", "n", "y", "y"]
    assert math.isclose(cohens_kappa(a, b), 0.4)


def test_percentile():
    assert percentile([5, 1, 3, 2, 4], 50) == 3
    assert percentile(list(range(1, 11)), 95) == 10
    assert percentile([], 50) is None


def test_combine_runs_agreement_keeps_the_label_a_split_becomes_uncertain():
    assert combine_runs([L("incorrect", "PP.05"), L("incorrect", "PP.05")]) == (L("incorrect", "PP.05"), False)
    assert combine_runs([L("correct"), L("incorrect", "PP.05")]) == (L("uncertain"), True)
    # Same verdict, different code: the diagnosis is not settled either.
    assert combine_runs([L("incorrect", "PI.03"), L("incorrect", "PI.08")])[1] is True
    assert combine_runs([L("correct")])[1] is False
    with pytest.raises(ValueError):
        combine_runs([])


def test_combine_judges_a_split_on_the_code_alone_stays_incorrect_with_no_code():
    assert combine_judges((L("incorrect", "PI.03"), L("incorrect", "PI.08"))) == (L("incorrect"), False, True)
    assert combine_judges((L("incorrect", "PI.03"), L("incorrect", "PI.03")))[0] == L("incorrect", "PI.03")
    assert combine_judges((L("correct"), L("incorrect", "PI.03"))) == (L("uncertain"), True, False)


def test_evaluator_metrics_leaves_gold_incorrect_with_no_code_out_of_diagnosis_not_precision():
    m = evaluator_metrics(
        [
            ScoredRow(L("incorrect"), L("incorrect", "PI.03")),
            ScoredRow(L("incorrect", "PI.01"), L("incorrect", "PI.01")),
        ]
    )
    assert m.precision_incorrect == 1
    assert m.diagnosis_n == 1
    assert m.diagnosis_top1 == 1
