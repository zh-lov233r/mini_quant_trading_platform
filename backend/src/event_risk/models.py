"""Reviewed official event evidence; never part of the Paper execution path."""
from uuid import uuid4
from sqlalchemy import BigInteger, CheckConstraint, Column, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from src.models.tables import Base, JSON_VARIANT, datetime_utc


def identity():
    return str(uuid4())


class EventRiskEvent(Base):
    __tablename__ = 'event_risk_events'
    __table_args__ = (CheckConstraint("event_type IN ('clinical_result','regulatory_decision')", name='ck_event_risk_type'),)
    id = Column(String(64), primary_key=True, default=identity)
    instrument_id = Column(BigInteger, ForeignKey('instruments.id'), nullable=False, index=True)
    event_type = Column(String(32), nullable=False)
    current_revision = Column(Integer, nullable=False, default=1)
    recorded_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class EventRiskRevision(Base):
    __tablename__ = 'event_risk_revisions'
    __table_args__ = (
        UniqueConstraint('event_id', 'revision', name='uq_event_risk_revision'),
        CheckConstraint('revision > 0', name='ck_event_risk_revision_positive'),
        CheckConstraint('latest_date >= earliest_date', name='ck_event_risk_date_range'),
        CheckConstraint("date_precision IN ('day','month','quarter')", name='ck_event_risk_precision'),
        CheckConstraint("lifecycle IN ('expected','resolved','cancelled')", name='ck_event_risk_lifecycle'),
        CheckConstraint("(lifecycle = 'resolved') = (actual_date IS NOT NULL)", name='ck_event_risk_actual_date'),
        CheckConstraint("status IN ('pending_review','approved','rejected','withdrawn')", name='ck_event_risk_status'),
    )
    id = Column(String(64), primary_key=True, default=identity)
    event_id = Column(String(64), ForeignKey('event_risk_events.id'), nullable=False, index=True)
    revision = Column(Integer, nullable=False)
    title = Column(String(200), nullable=False)
    earliest_date = Column(Date, nullable=False)
    latest_date = Column(Date, nullable=False)
    date_precision = Column(String(16), nullable=False)
    lifecycle = Column(String(16), nullable=False)
    actual_date = Column(Date)
    source_url = Column(Text, nullable=False)
    source_authority = Column(String(16), nullable=False)
    source_published_at = Column(DateTime(timezone=True), nullable=False)
    source_excerpt = Column(Text, nullable=False)
    source_sha256 = Column(String(64), nullable=False)
    status = Column(String(24), nullable=False, default='pending_review')
    recorded_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
    reviewed_at = Column(DateTime(timezone=True))
    review_reason = Column(Text)
    withdrawn_at = Column(DateTime(timezone=True))
    withdrawal_reason = Column(Text)


class EventRiskCoverage(Base):
    __tablename__ = 'event_risk_coverage'
    __table_args__ = (
        CheckConstraint('date_end >= date_start', name='ck_event_risk_coverage_range'),
        CheckConstraint("status IN ('pending_review','approved','rejected','withdrawn')", name='ck_event_risk_coverage_status'),
    )
    id = Column(String(64), primary_key=True, default=identity)
    instrument_id = Column(BigInteger, ForeignKey('instruments.id'), nullable=False, index=True)
    date_start = Column(Date, nullable=False)
    date_end = Column(Date, nullable=False)
    # Each attestation covers both event types over the entire specified interval.
    sources = Column(JSON_VARIANT, nullable=False)
    note = Column(Text, nullable=False)
    source_sha256 = Column(String(64), nullable=False)
    status = Column(String(24), nullable=False, default='pending_review')
    recorded_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
    reviewed_at = Column(DateTime(timezone=True))
    review_reason = Column(Text)
    withdrawn_at = Column(DateTime(timezone=True))
    withdrawal_reason = Column(Text)


class EventRiskOperation(Base):
    __tablename__ = 'event_risk_operations'
    id = Column(String(64), primary_key=True)
    request_hash = Column(String(64), nullable=False)
    operation = Column(String(100), nullable=False)
    arguments = Column(JSON_VARIANT, nullable=False)
    result = Column(JSON_VARIANT, nullable=False)
    recorded_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
