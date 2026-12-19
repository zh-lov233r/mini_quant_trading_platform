"""Immutable knowledge revisions; publishing is a human operation."""
import uuid
from sqlalchemy import Column, String, Text, Integer, BigInteger, DateTime, ForeignKey, UniqueConstraint, CheckConstraint
from src.models.tables import Base, JSON_VARIANT, datetime_utc


def identity():
    return str(uuid.uuid4())


class KnowledgeWorkspace(Base):
    __tablename__ = 'knowledge_workspaces'
    id = Column(String(64), primary_key=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class KnowledgeAsset(Base):
    __tablename__ = 'knowledge_assets'
    id = Column(String(64), primary_key=True, default=identity)
    idempotency_key = Column(String(128), nullable=False, unique=True)
    filename = Column(String(255), nullable=False)
    kind = Column(String(24), nullable=False)
    media_type = Column(String(128), nullable=False)
    size_bytes = Column(BigInteger, nullable=False)
    sha256 = Column(String(64), nullable=False)
    status = Column(String(24), nullable=False)
    file_metadata = Column(JSON_VARIANT, nullable=False, default=dict)
    error_code = Column(String(80))
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class KnowledgeItem(Base):
    __tablename__ = 'knowledge_items'
    __table_args__ = (CheckConstraint("kind IN ('lesson','document')", name='ck_knowledge_kind'),)
    id = Column(String(64), primary_key=True, default=identity)
    kind = Column(String(24), nullable=False)
    current_revision = Column(Integer, nullable=False, default=1)
    published_revision = Column(Integer)
    source_project_id = Column(String(64), ForeignKey('research_projects.id'), index=True)
    source_topic_id = Column(String(64), ForeignKey('research_topics.id'), index=True)
    asset_id = Column(String(64), ForeignKey('knowledge_assets.id'))
    withdrawn_at = Column(DateTime(timezone=True))
    withdrawal_reason = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc, onupdate=datetime_utc)


class KnowledgeRevision(Base):
    __tablename__ = 'knowledge_revisions'
    __table_args__ = (UniqueConstraint('item_id', 'revision', name='uq_knowledge_revision'),
        CheckConstraint("status IN ('pending_review','published','rejected','superseded')", name='ck_knowledge_revision_status'))
    id = Column(String(64), primary_key=True, default=identity)
    item_id = Column(String(64), ForeignKey('knowledge_items.id'), nullable=False, index=True)
    revision = Column(Integer, nullable=False)
    status = Column(String(24), nullable=False, default='pending_review')
    title = Column(String(160), nullable=False)
    summary = Column(Text, nullable=False)
    content = Column(Text, nullable=False)
    strategy_types = Column(JSON_VARIANT, nullable=False, default=list)
    tags = Column(JSON_VARIANT, nullable=False, default=list)
    applicability = Column(Text, nullable=False, default='')
    limitations = Column(Text, nullable=False, default='')
    coverage_note = Column(Text, nullable=False, default='')
    conflicts_with = Column(JSON_VARIANT, nullable=False, default=list)
    sources = Column(JSON_VARIANT, nullable=False, default=list)
    source_fingerprint = Column(String(64), nullable=False)
    job_id = Column(String(64), ForeignKey('knowledge_jobs.id'))
    turn_id = Column(String(64), ForeignKey('codex_turns.id'))
    review_reason = Column(Text)
    reviewed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class KnowledgeJob(Base):
    __tablename__ = 'knowledge_jobs'
    __table_args__ = (CheckConstraint("status IN ('queued','running','paused','completed','failed')", name='ck_knowledge_job_status'),)
    id = Column(String(64), primary_key=True, default=identity)
    idempotency_key = Column(String(128), nullable=False, unique=True)
    request_hash = Column(String(64), nullable=False)
    kind = Column(String(24), nullable=False)
    title = Column(String(160), nullable=False)
    status = Column(String(24), nullable=False, default='queued')
    block_reason = Column(String(80))
    source_project_id = Column(String(64), ForeignKey('research_projects.id'), index=True)
    source_topic_id = Column(String(64), ForeignKey('research_topics.id'), index=True)
    asset_id = Column(String(64), ForeignKey('knowledge_assets.id'))
    conversation_id = Column(String(64), ForeignKey('codex_conversations.id'))
    config_id = Column(String(64), ForeignKey('codex_configurations.id'))
    ai_task_id = Column(String(64), ForeignKey('ai_tasks.id'), unique=True)
    manifest = Column(JSON_VARIANT, nullable=False, default=dict)
    total_steps = Column(Integer, nullable=False, default=0)
    completed_steps = Column(Integer, nullable=False, default=0)
    current_step = Column(Integer, nullable=False, default=0)
    coverage_note = Column(Text, nullable=False, default='')
    item_ids = Column(JSON_VARIANT, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc, onupdate=datetime_utc)


class KnowledgeJobStep(Base):
    __tablename__ = 'knowledge_job_steps'
    __table_args__ = (UniqueConstraint('job_id', 'sequence', name='uq_knowledge_job_step'),)
    id = Column(String(64), primary_key=True, default=identity)
    job_id = Column(String(64), ForeignKey('knowledge_jobs.id'), nullable=False, index=True)
    sequence = Column(Integer, nullable=False)
    stage = Column(String(24), nullable=False)
    status = Column(String(24), nullable=False, default='pending')
    input_content = Column(Text, nullable=False)
    input_fingerprint = Column(String(64), nullable=False)
    sources = Column(JSON_VARIANT, nullable=False, default=list)
    result = Column(JSON_VARIANT)
    turn_id = Column(String(64), ForeignKey('codex_turns.id'))
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
