"""Audited economic interpretations; vendor observations remain in corporate_actions."""
from sqlalchemy import BigInteger, CheckConstraint, Column, Date, DateTime, ForeignKey, String, func

from src.models.tables import Base, JSON_VARIANT


class CorporateActionResolution(Base):
    __tablename__ = "corporate_action_resolutions"
    __table_args__ = (
        CheckConstraint("action_family IN ('split', 'cash_dividend')", name="ck_ca_resolution_family"),
        CheckConstraint("length(source_fingerprint) = 64", name="ck_ca_resolution_fingerprint"),
        CheckConstraint("length(trim(reviewed_by)) > 0", name="ck_ca_resolution_reviewer"),
    )

    instrument_id = Column(BigInteger, ForeignKey("instruments.id"), primary_key=True)
    ex_date = Column(Date, primary_key=True)
    action_family = Column(String(16), primary_key=True)
    source_fingerprint = Column(String(64), primary_key=True)
    canonical_actions = Column(JSON_VARIANT, nullable=False)
    evidence = Column(JSON_VARIANT, nullable=False)
    reviewed_by = Column(String(200), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
