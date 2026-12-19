"""Research-local references and immutable, editable document revisions."""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint
from src.models.tables import Base, JSON_VARIANT, datetime_utc
from uuid import uuid4


class ResearchContext(Base):
    __tablename__ = 'research_contexts'
    __table_args__ = (CheckConstraint('(draft_id IS NOT NULL AND topic_id IS NULL) OR (draft_id IS NULL AND topic_id IS NOT NULL)', name='ck_research_context_owner'),)
    id = Column(String(80), primary_key=True)
    draft_id = Column(String(64), ForeignKey('research_task_drafts.id'), unique=True)
    topic_id = Column(String(64), ForeignKey('research_topics.id'), unique=True)
    revision = Column(Integer, nullable=False, default=1)
    references = Column(JSON_VARIANT, nullable=False, default=list)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc, onupdate=datetime_utc)


class ResearchDocument(Base):
    __tablename__ = 'research_documents'
    __table_args__ = (CheckConstraint("kind IN ('markdown','table','code')", name='ck_research_document_kind'),)
    id = Column(String(64), primary_key=True, default=lambda: str(uuid4()))
    context_id = Column(String(80), ForeignKey('research_contexts.id'), nullable=False, index=True)
    kind = Column(String(16), nullable=False)
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc, onupdate=datetime_utc)


class ResearchDocumentRevision(Base):
    __tablename__ = 'research_document_revisions'
    __table_args__ = (UniqueConstraint('document_id', 'revision', name='uq_research_document_revision'),)
    id = Column(String(64), primary_key=True, default=lambda: str(uuid4()))
    document_id = Column(String(64), ForeignKey('research_documents.id'), nullable=False, index=True)
    revision = Column(Integer, nullable=False)
    title = Column(String(160), nullable=False)
    content = Column(JSON_VARIANT, nullable=False)
    language = Column(String(40))
    sources = Column(JSON_VARIANT, nullable=False, default=list)
    turn_id = Column(String(64), ForeignKey('codex_turns.id'))
    created_by = Column(String(16), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class ResearchTurnArtifact(Base):
    __tablename__ = 'research_turn_artifacts'
    __table_args__ = (UniqueConstraint('turn_id', 'reference_key', name='uq_research_turn_artifact'),)
    id = Column(String(64), primary_key=True, default=lambda: str(uuid4()))
    turn_id = Column(String(64), ForeignKey('codex_turns.id'), nullable=False, index=True)
    reference_key = Column(String(64), nullable=False)
    reference = Column(JSON_VARIANT, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class ResearchApprovedContext(Base):
    __tablename__ = 'research_approved_contexts'
    plan_id = Column(String(64), ForeignKey('research_plans.id'), primary_key=True)
    snapshot = Column(JSON_VARIANT, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
