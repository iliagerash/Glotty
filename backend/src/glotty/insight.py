"""
The insight gate (§9, §10, §11), ported from src/lib/insight/gate.ts: whether a
candidate diagnosis may be shown to the learner, and in which register.

The phrasings are still keyed by the v1 codes (PI.*, PP.*); the approved v2
codes (ASP.*, PRP.*) fall back to the generic phrasing until they get their own
(step 7, insight phrasing).
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

Register = Literal["unhedged", "hedged", "blocked"]

POSTERIOR_MIN = 0.75
UNHEDGED_MIN = 0.85
OBSERVATIONS_MIN = 4
ACTIVITY_TYPES_MIN = 2
SESSIONS_MIN = 2
CONFIDENCE_MIN = 0.7


@dataclass(frozen=True)
class SupportingObservation:
    event_id: str
    session_id: str
    activity_type: str
    eval_confidence: float
    occurred_at: datetime


@dataclass(frozen=True)
class CandidateInsight:
    diagnosis_code: str
    concept_id: str
    posterior_probability: float
    observations: list[SupportingObservation]
    counter_hypothesis_probed: bool
    counter_hypothesis_code: str | None = None


@dataclass(frozen=True)
class GateMetrics:
    posterior_probability: float
    observation_count: int
    distinct_activity_types: int
    distinct_sessions: int
    counter_hypothesis_probed: bool
    all_confidence_above_threshold: bool


@dataclass(frozen=True)
class GateResult:
    passes_gate: bool
    register: Register
    reasons_blocked: list[str]
    metrics: GateMetrics


@dataclass(frozen=True)
class SurfacedInsight:
    diagnosis_code: str
    concept_id: str
    register: Literal["unhedged", "hedged"]
    text: str
    confidence: float
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


def check_insight_gate(candidate: CandidateInsight, circuit_breaker_active: bool = False) -> GateResult:
    """All six conditions of the gate (§9) must hold; the safety circuit breaker (§11) blocks everything."""
    obs = candidate.observations
    if circuit_breaker_active:
        return GateResult(
            False,
            "blocked",
            ["Safety circuit breaker active (wrong-insight budget exceeded 3%)."],
            GateMetrics(candidate.posterior_probability, len(obs), 0, 0, candidate.counter_hypothesis_probed, False),
        )

    reasons = []
    posterior = candidate.posterior_probability >= POSTERIOR_MIN
    if not posterior:
        reasons.append(
            f"Posterior probability ({candidate.posterior_probability:.2f}) is below {POSTERIOR_MIN} threshold."
        )
    enough = len(obs) >= OBSERVATIONS_MIN
    if not enough:
        reasons.append(f"Supporting observations ({len(obs)}) is below the required {OBSERVATIONS_MIN}.")
    activities = len({o.activity_type for o in obs})
    if activities < ACTIVITY_TYPES_MIN:
        reasons.append(f"Observations span only {activities} activity type(s); minimum {ACTIVITY_TYPES_MIN} required.")
    sessions = len({o.session_id for o in obs})
    if sessions < SESSIONS_MIN:
        reasons.append(f"Observations span only {sessions} session(s); minimum {SESSIONS_MIN} required.")
    probed = candidate.counter_hypothesis_probed
    if not probed:
        reasons.append(
            f"Leading counter-hypothesis ({candidate.counter_hypothesis_code or 'alternative'}) has not been probed."
        )
    confident = all(o.eval_confidence >= CONFIDENCE_MIN for o in obs)
    if not confident:
        reasons.append(f"One or more supporting observations have evaluator confidence below {CONFIDENCE_MIN}.")

    passes = (
        posterior and enough and activities >= ACTIVITY_TYPES_MIN and sessions >= SESSIONS_MIN and probed and confident
    )
    register: Register = "blocked"
    if passes:
        register = "unhedged" if candidate.posterior_probability >= UNHEDGED_MIN else "hedged"
    return GateResult(
        passes,
        register,
        reasons,
        GateMetrics(candidate.posterior_probability, len(obs), activities, sessions, probed, confident),
    )


def format_surfaced_insight(
    code: str, concept_id: str, register: Literal["unhedged", "hedged"], confidence: float
) -> SurfacedInsight:
    """The pedagogical phrasing in the hedged or unhedged register (§10)."""
    phrasing = INSIGHT_PHRASINGS.get(code) or {
        "unhedged": f"You have an identifiable pattern with {code}.",
        "hedged": f"We think you may be experiencing some instability with {code}. Let's test this soon.",
    }
    return SurfacedInsight(code, concept_id, register, phrasing[register], confidence)


INSIGHT_PHRASINGS: dict[str, dict[str, str]] = {
    "PI.01": {
        "unhedged": "You understand the imperfect conceptually, but when telling a story spontaneously, you tend to use the preterite for background scene-setting.",
        "hedged": "It looks like your past-tense choices when setting the background of a story might be shifting to the preterite. A couple of quick items next time will confirm.",
    },
    "PI.06": {
        "unhedged": "You consistently flatten past narratives entirely into the preterite, leaving out the aspectual camera-angle provided by the imperfect.",
        "hedged": "In longer stories, you might be defaulting everything to the preterite. We will test a scene-setting contrast next session.",
    },
    "PP.01": {
        "unhedged": "Your por/para difficulty isn't about rules generally. You consistently confuse beneficiary (acting on behalf of someone, por) with purpose or recipient (para).",
        "hedged": "I think your por/para errors are specifically about beneficiary versus purpose rather than the rules generally. Two quick items will tell us.",
    },
    "PP.03": {
        "unhedged": "You frequently collapse backward-looking cause (por) into forward-looking purpose (para).",
        "hedged": "It appears you may be treating causes and goals similarly when choosing between por and para. We'll verify this distinction.",
    },
}
