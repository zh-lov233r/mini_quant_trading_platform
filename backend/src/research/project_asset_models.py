"""Project membership references independent strategy versions."""
from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from src.models.tables import Base


class ProjectStrategyLink(Base):
    __tablename__ = 'project_strategy_links'
    __table_args__ = (
        CheckConstraint("purpose IN ('baseline','optimize','compare','outcome')", name='ck_project_strategy_purpose'),
        CheckConstraint('revision > 0', name='ck_project_strategy_revision'),
    )
    project_id = Column(String(64), ForeignKey('research_projects.id', ondelete='RESTRICT'), primary_key=True)
    strategy_id = Column(UUID(as_uuid=True), ForeignKey('strategies.id', ondelete='RESTRICT'), primary_key=True)
    purpose = Column(String(16), nullable=False)
    note = Column(Text, nullable=False, default='')
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))

