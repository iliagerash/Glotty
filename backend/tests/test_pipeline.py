"""The data pipeline's pure parts: the preference filter's rules, sampling, corpus text and the LM experiment helpers."""

import pytest

from glotty.corpora.cowsl2h import _trim
from glotty.detect.experiment import _right_word, auc, parse_model
from glotty.pipeline.verify import changes_from_notes, item_verdict


def test_changes_come_from_an_instructor_note():
    assert changes_from_notes("instructor corrected: fue -> era; para -> por") == [
        {"from": "fue", "to": "era"},
        {"from": "para", "to": "por"},
    ]
    assert changes_from_notes("instructor kept: era") == []
    assert changes_from_notes(None) == []


def test_an_item_is_an_error_only_when_every_change_is():
    v = lambda *vs: [{"verdict": x} for x in vs]  # noqa: E731
    assert item_verdict(v("clear_error", "clear_error")) == "error"
    assert item_verdict(v("acceptable", "acceptable")) == "acceptable"
    assert item_verdict(v("clear_error", "acceptable")) == "drop"
    assert item_verdict(v("unclear")) == "drop"


def test_trim_strips_a_byte_order_mark_like_javascript():
    assert _trim("\ufeff  Hola mundo \n") == "Hola mundo"


def test_model_specs_take_an_optional_revision():
    ref = parse_model("causal:Qwen/Qwen2.5-1.5B")
    assert (ref.kind, ref.name, ref.revision, ref.slug) == (
        "causal",
        "Qwen/Qwen2.5-1.5B",
        "main",
        "causal_Qwen_Qwen2.5_1.5B",
    )
    assert parse_model("mlm:dccuchile/bert-base-spanish-wwm-cased@c4d8").revision == "c4d8"
    with pytest.raises(ValueError):
        parse_model("seq2seq:t5")


def test_auc_and_the_right_word():
    assert auc([3.0, 2.0], [1.0, 0.0]) == 1.0
    assert auc([1.0], [1.0]) == 0.5
    assert _right_word("Fue", {"corrected": [{"from": "fue,", "to": "era"}]})
    assert not _right_word("para", {"corrected": [{"from": "fue", "to": "era"}]})
