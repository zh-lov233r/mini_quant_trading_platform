"""Private uploaded reference files. Binding survives removal from active context."""
from datetime import UTC, datetime
from uuid import uuid4
from sqlalchemy import Column, String, Integer, DateTime, Text, UniqueConstraint, CheckConstraint
from src.models.tables import Base, JSON_VARIANT


class ResearchContextFile(Base):
    __tablename__ = 'research_context_files'
    __table_args__ = (
        UniqueConstraint('owner_hash', 'idempotency_key', name='uq_context_file_upload'),
        CheckConstraint("status IN ('ready','failed')", name='ck_context_file_status'),
        CheckConstraint('size_bytes > 0 AND size_bytes <= 26214400', name='ck_context_file_size'),
    )
    id = Column(String(64), primary_key=True, default=lambda: str(uuid4()))
    owner_hash = Column(String(64), nullable=False)
    research_id = Column(String(80), index=True)
    idempotency_key = Column(String(128), nullable=False)
    filename = Column(String(255), nullable=False)
    kind = Column(String(16), nullable=False)
    media_type = Column(String(100), nullable=False)
    size_bytes = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False)
    status = Column(String(16), nullable=False)
    file_metadata = Column('metadata', JSON_VARIANT, nullable=False, default=dict)
    error_code = Column(String(80))
    error_message = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    expires_at = Column(DateTime(timezone=True), nullable=True)
