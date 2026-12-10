"""
The database tables, as SQLAlchemy models; Alembic migrations (backend/migrations)
are generated from them. Two Postgres schemas:

    public  the domain: events, the concept graph, taxonomy codes, sessions,
            insight feedback, learner state snapshots (converted from the
            Drizzle schema, src/db/schema.ts, 2026-10-23)
    auth    users, provider identities, refresh tokens, one-time tokens (glotty.auth)

Ids are UUIDs, times are timestamptz, structured values are jsonb, lists of
codes are text[]. Enumerations are text columns with a CHECK constraint, so
adding a value is a one-line migration.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    ARRAY,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Constraint names Alembic can rely on.
NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))


def _now(nullable: bool = False) -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=nullable, server_default=func.now())


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


# --- auth -------------------------------------------------------------------


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        # Emails are unique regardless of case; stored as the user typed them.
        Index("uq_users_email_lower", func.lower(text("email")), unique=True),
        {"schema": "auth"},
    )

    id: Mapped[uuid.UUID] = _id()
    email: Mapped[str] = mapped_column(Text)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    name: Mapped[str | None] = mapped_column(Text)
    # argon2id; None for an account that signs in only through a provider.
    password_hash: Mapped[str | None] = mapped_column(Text)
    # In every access token; bumped to invalidate all of them (password change or reset).
    token_version: Mapped[int] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class Identity(Base):
    """A Google or Apple account linked to a user (OpenID Connect subject)."""

    __tablename__ = "identities"
    __table_args__ = (UniqueConstraint("provider", "subject"), {"schema": "auth"})

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth.users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    subject: Mapped[str] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class RefreshToken(Base):
    """
    Opaque refresh tokens, stored as SHA-256 hashes. Each use rotates the token
    within its family; presenting a used token again revokes the whole family.
    """

    __tablename__ = "refresh_tokens"
    __table_args__ = {"schema": "auth"}

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth.users.id", ondelete="CASCADE"), index=True)
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user_agent: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()


ONE_TIME_PURPOSES = ("verify_email", "reset_password")


class OneTimeToken(Base):
    """Email verification and password reset links: single use, short-lived, stored as hashes."""

    __tablename__ = "one_time_tokens"
    __table_args__ = (CheckConstraint(_one_of("purpose", ONE_TIME_PURPOSES), name="purpose"), {"schema": "auth"})

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth.users.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(32))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


# --- public: the event log (Appendix A) -----------------------------------------

EVALUATIONS = ("correct", "incorrect", "uncertain", "unscored")
ACTIVITIES = (
    "cloze",
    "forced_choice",
    "transformation",
    "constrained_production",
    "free_production",
    "conversation_turn",
    "reading",
    "listening",
    "explanation_view",
    "diagnostic_item",
)
EXPOSURES = ("drill", "conversation", "reading", "review", "diagnostic")


class Event(Base):
    """
    One learner turn, immutable (§33, §34): triggers reject UPDATE, and DELETE
    except through public.erase_user_events (account deletion). The API's
    role has no UPDATE or DELETE grant on it.
    """

    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint(_one_of("activity_type", ACTIVITIES), name="activity_type"),
        CheckConstraint(_one_of("evaluation", EVALUATIONS), name="evaluation"),
        CheckConstraint(_one_of("exposure_context", EXPOSURES), name="exposure_context"),
        Index("ix_events_user_occurred", "user_id", text("occurred_at DESC")),
        Index("ix_events_evaluator_version", "evaluator_version"),
        Index("ix_events_exploration", "occurred_at", postgresql_where=text("is_exploration")),
    )

    event_id: Mapped[uuid.UUID] = _id()
    schema_version: Mapped[int] = mapped_column(Integer, server_default="1")
    # No cascade: an account's events go only through erase_user_events.
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth.users.id", ondelete="RESTRICT"))
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    occurred_at: Mapped[datetime] = _now()

    # Linguistic context
    language: Mapped[str] = mapped_column(String(16))  # BCP-47, e.g. 'es'
    l1_languages: Mapped[list[str]] = mapped_column(ARRAY(Text))
    concept_ids: Mapped[list[str]] = mapped_column(ARRAY(Text))

    # The interaction
    activity_type: Mapped[str] = mapped_column(String(32))
    item_id: Mapped[str | None] = mapped_column(Text)
    prompt_text: Mapped[str | None] = mapped_column(Text)
    raw_response: Mapped[str | None] = mapped_column(Text)  # never discarded
    response_modality: Mapped[str] = mapped_column(String(16), server_default="text")  # text | speech | choice
    latency_ms: Mapped[int | None] = mapped_column(Integer)  # the learner's response time only

    # Evaluation (derived, re-computable)
    evaluation: Mapped[str] = mapped_column(String(16))
    eval_confidence: Mapped[float | None] = mapped_column(Float)
    diagnosis_code: Mapped[str | None] = mapped_column(Text)  # taxonomy code or 'UNKNOWN'
    diagnosis_confidence: Mapped[float | None] = mapped_column(Float)
    evaluator_version: Mapped[str] = mapped_column(Text)
    eval_path: Mapped[str] = mapped_column(String(8))  # sync | async

    # Provenance
    generator_version: Mapped[str | None] = mapped_column(Text)
    item_answer_key: Mapped[Any | None] = mapped_column(JSONB)

    # Policy and causal identification (NOT NULL from the first event, §33)
    policy_action: Mapped[str] = mapped_column(Text)
    policy_candidates: Mapped[list[dict]] = mapped_column(JSONB)  # [{action, est_value}]
    propensity: Mapped[float] = mapped_column(Float)  # P(chosen | state)
    is_exploration: Mapped[bool] = mapped_column(Boolean)
    exploration_type: Mapped[str | None] = mapped_column(String(16))  # near_tie | style | jitter | control
    cohort: Mapped[str] = mapped_column(String(16), server_default="adaptive")  # adaptive | control

    # Weighting
    exposure_context: Mapped[str] = mapped_column(String(16))
    evidence_weight: Mapped[float] = mapped_column(Float)  # §16


# --- public: the concept graph and taxonomy (§18, Appendices B and C) -------------


class Concept(Base):
    __tablename__ = "concepts"

    id: Mapped[str] = mapped_column(Text, primary_key=True)  # e.g. es.gram.aspect.pret_imp
    name: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(Text)
    cefr_level: Mapped[str | None] = mapped_column(String(8))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class ConceptEdge(Base):
    __tablename__ = "concept_edges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(ForeignKey("concepts.id", ondelete="CASCADE"), index=True)
    target: Mapped[str] = mapped_column(ForeignKey("concepts.id", ondelete="CASCADE"), index=True)
    edge_type: Mapped[str] = mapped_column(String(32))  # prerequisite | contrasts_with | instance_of | interferes_with
    created_at: Mapped[datetime] = _now()


class TaxonomyCode(Base):
    __tablename__ = "taxonomy_codes"

    code: Mapped[str] = mapped_column(String(16), primary_key=True)  # e.g. ASP.01, PRP.03
    # Taxonomy version, e.g. v2 (data/taxonomy/<lang>/<version>-<concept>.json).
    version: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(Text)
    definition: Mapped[str] = mapped_column(Text)
    positive_examples: Mapped[list[str]] = mapped_column(JSONB)
    negative_examples: Mapped[list[str]] = mapped_column(JSONB)
    distinguishing_probe: Mapped[str] = mapped_column(Text)
    intervention_family: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


# --- public: sessions, feedback and learner state (§11, §35, §41) -----------------


class LearningSession(Base):
    __tablename__ = "learning_sessions"
    __table_args__ = (Index("ix_learning_sessions_user_started", "user_id", text("started_at DESC")),)

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth.users.id", ondelete="CASCADE"))
    session_number: Mapped[int] = mapped_column(Integer, server_default="1")
    status: Mapped[str] = mapped_column(String(16), server_default="active")  # active | completed
    goal: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = _now()
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    summary: Mapped[Any | None] = mapped_column(JSONB)
    # [{id, code, hedged, text, confidence}]
    surfaced_insights: Mapped[list[dict] | None] = mapped_column(JSONB)


class InsightFeedback(Base):
    __tablename__ = "insight_feedbacks"
    __table_args__ = (CheckConstraint(_one_of("rating", ("useful", "not_useful", "wrong")), name="rating"),)

    id: Mapped[uuid.UUID] = _id()
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("learning_sessions.id", ondelete="SET NULL"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth.users.id", ondelete="CASCADE"), index=True)
    diagnosis_code: Mapped[str] = mapped_column(String(16))
    rating: Mapped[str] = mapped_column(String(16))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class LearnerStateSnapshot(Base):
    __tablename__ = "learner_state_snapshots"
    __table_args__ = (Index("ix_learner_state_snapshots_user_date", "user_id", text("snapshot_date DESC")),)

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth.users.id", ondelete="CASCADE"))
    snapshot_date: Mapped[date] = mapped_column(Date)
    language: Mapped[str] = mapped_column(String(16), server_default="es")
    # concept_id -> {estimate, uncertainty, obs_count, levels}
    states: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _now()


# --- public: practice items (step 3, §22) -----------------------------------------


class Item(Base):
    """
    A practice item with its answer key (glotty.items), loaded from
    data/items by `glotty db seed`. Items are never edited in place: a changed
    passage is a new id; one dropped from the files is retired, not deleted,
    since events refer to it.
    """

    __tablename__ = "items"
    __table_args__ = (
        Index("ix_items_language_concept", "language", "concept", postgresql_where=text("retired_at IS NULL")),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)  # e.g. es-pret_imp-3f2a9c01de
    language: Mapped[str] = mapped_column(String(16))
    concept: Mapped[str] = mapped_column(String(32))  # the language pack's key, e.g. pret_imp
    concept_id: Mapped[str] = mapped_column(Text)  # the cluster, e.g. es.gram.aspect.pret_imp
    level: Mapped[str] = mapped_column(String(8))
    formats: Mapped[list[str]] = mapped_column(ARRAY(Text))
    code: Mapped[str] = mapped_column(String(16))  # the code the distractor reveals
    # {context, sentence, lemma}: what the learner sees.
    content: Mapped[dict] = mapped_column(JSONB)
    # {answers, distractors: [{form, code}], values}: never sent to the learner before they answer.
    answer_key: Mapped[dict] = mapped_column(JSONB)
    generator_version: Mapped[str] = mapped_column(Text)
    validation: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _now()
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
