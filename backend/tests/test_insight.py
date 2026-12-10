"""The insight gate (ported from tests/insight/gate.test.ts)."""

from dataclasses import replace
from datetime import UTC, datetime

from glotty.insight import CandidateInsight, SupportingObservation, check_insight_gate, format_surfaced_insight


def obs(event: str, session: str, activity: str, confidence: float) -> SupportingObservation:
    return SupportingObservation(event, session, activity, confidence, datetime.now(UTC))


VALID = CandidateInsight(
    diagnosis_code="PP.01",
    concept_id="es.sem.por_para",
    posterior_probability=0.88,
    observations=[
        obs("e1", "s1", "conversation_turn", 0.85),
        obs("e2", "s1", "constrained_production", 0.9),
        obs("e3", "s2", "diagnostic_item", 0.8),
        obs("e4", "s2", "transformation", 0.75),
    ],
    counter_hypothesis_probed=True,
    counter_hypothesis_code="PP.06",
)


def test_a_confident_candidate_passes_unhedged():
    r = check_insight_gate(VALID)
    assert (r.passes_gate, r.register, r.reasons_blocked) == (True, "unhedged", [])


def test_a_less_certain_candidate_passes_hedged():
    assert check_insight_gate(replace(VALID, posterior_probability=0.79)).register == "hedged"


def test_one_session_blocks():
    one = replace(VALID, observations=[replace(o, session_id="s1") for o in VALID.observations])
    r = check_insight_gate(one)
    assert not r.passes_gate and r.metrics.distinct_sessions == 1


def test_an_unprobed_counter_hypothesis_blocks():
    r = check_insight_gate(replace(VALID, counter_hypothesis_probed=False))
    assert not r.passes_gate and "PP.06" in r.reasons_blocked[0]


def test_each_remaining_condition_blocks():
    assert not check_insight_gate(replace(VALID, posterior_probability=0.74)).passes_gate
    assert not check_insight_gate(replace(VALID, observations=VALID.observations[:3])).passes_gate
    same_activity = [replace(o, activity_type="cloze") for o in VALID.observations]
    assert not check_insight_gate(replace(VALID, observations=same_activity)).passes_gate
    shaky = [*VALID.observations[:3], replace(VALID.observations[3], eval_confidence=0.69)]
    assert not check_insight_gate(replace(VALID, observations=shaky)).passes_gate


def test_the_circuit_breaker_blocks_everything():
    r = check_insight_gate(VALID, circuit_breaker_active=True)
    assert (r.passes_gate, r.register) == (False, "blocked")


def test_phrasing_names_the_contrast():
    assert "beneficiary" in format_surfaced_insight("PP.01", "es.sem.por_para", "unhedged", 0.9).text
    assert "ASP.01" in format_surfaced_insight("ASP.01", "es.gram.aspect.pret_imp", "hedged", 0.8).text
