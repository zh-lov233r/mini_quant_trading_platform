"""Durable engineering work and short-lived, immutable research runtimes."""
from datetime import UTC, datetime
from uuid import uuid4
from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from src.models.tables import Base, JSON_VARIANT


def now():
    return datetime.now(UTC)


class EngineeringRun(Base):
    __tablename__ = "research_engineering_runs"
    __table_args__ = (UniqueConstraint("topic_id", "revision", name="uq_engineering_revision"),
        CheckConstraint("status IN ('draft','queued','developing','validating','ready','researching','awaiting_adoption','completed','failed','cancelled','uncertain')", name="ck_engineering_status"))
    id = Column(String(64), primary_key=True, default=lambda: str(uuid4()))
    topic_id = Column(String(64), ForeignKey("research_topics.id"), nullable=False, index=True)
    revision = Column(Integer, nullable=False)
    spec = Column(JSON_VARIANT, nullable=False)
    status = Column(String(32), nullable=False, default="draft", index=True)
    approved_at = Column(DateTime(timezone=True))
    approval_snapshot = Column(JSON_VARIANT, nullable=False, default=dict)
    base_commit = Column(String(64))
    source_commit = Column(String(64))
    worktree_path = Column(Text)
    thread_id = Column(String(128))
    remote_turn_id = Column(String(128))
    dispatch_id = Column(String(64))
    generation = Column(Integer, nullable=False, default=1)
    turn_count = Column(Integer, nullable=False, default=0)
    build_count = Column(Integer, nullable=False, default=0)
    lease_until = Column(DateTime(timezone=True))
    cancel_requested = Column(Boolean, nullable=False, default=False)
    result = Column(JSON_VARIANT, nullable=False, default=dict)
    error_code = Column(String(80))
    error_message = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=now, onupdate=now)


class RuntimeArtifact(Base):
    __tablename__ = "research_runtime_artifacts"
    __table_args__ = (UniqueConstraint("engineering_run_id", name="uq_engineering_artifact"),
        CheckConstraint("status IN ('ready','expired','revoked')", name="ck_runtime_artifact_status"))
    id = Column(String(64), primary_key=True, default=lambda: str(uuid4()))
    engineering_run_id = Column(String(64), ForeignKey("research_engineering_runs.id"), nullable=False)
    topic_id = Column(String(64), ForeignKey("research_topics.id"), nullable=False, index=True)
    status = Column(String(16), nullable=False, default="ready")
    strategy_type = Column(String(64), nullable=False)
    algorithm_revision = Column(Integer, nullable=False)
    source_commit = Column(String(64), nullable=False)
    artifact_sha256 = Column(String(64), nullable=False)
    storage_path = Column(Text, nullable=False)
    manifest = Column(JSON_VARIANT, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now)
    expires_at = Column(DateTime(timezone=True), nullable=True)


class ArtifactVerification(Base):
    __tablename__ = "research_artifact_verifications"
    id = Column(String(64), primary_key=True, default=lambda: str(uuid4()))
    candidate_id = Column(String(64), nullable=False, unique=True)
    plan_id = Column(String(64), ForeignKey("research_plans.id"), nullable=False)
    experiment_id = Column(String(64), nullable=False)
    source_trial_id = Column(String(64), nullable=False)
    status = Column(String(24), nullable=False, default="queued", index=True)
    attempt_count = Column(Integer, nullable=False, default=1)
    metrics = Column(JSON_VARIANT, nullable=False, default=dict)
    evidence = Column(JSON_VARIANT, nullable=False, default=dict)
    error_code = Column(String(80))
    error_message = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now)
    completed_at = Column(DateTime(timezone=True))


class ResearchOutcome(Base):
    __tablename__ = "research_outcomes"
    __table_args__ = (UniqueConstraint("topic_id", "candidate_id", name="uq_research_outcome_candidate"),)
    id = Column(String(64), primary_key=True, default=lambda: str(uuid4()))
    topic_id = Column(String(64), ForeignKey("research_topics.id"), nullable=False, index=True)
    candidate_id = Column(String(64), nullable=False)
    runtime_artifact_id = Column(String(64), ForeignKey("research_runtime_artifacts.id"))
    strategy_id = Column(String(64))
    status = Column(String(24), nullable=False, default="pending")
    rules = Column(JSON_VARIANT, nullable=False, default=dict)
    review = Column(JSON_VARIANT, nullable=False, default=dict)
    evidence_refs = Column(JSON_VARIANT, nullable=False, default=list)
    decision = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, default=now)
    decided_at = Column(DateTime(timezone=True))
