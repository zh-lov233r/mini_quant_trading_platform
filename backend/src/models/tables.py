# 数据模型; Data Model
from __future__ import annotations

import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    JSON,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import declarative_base, relationship


Base = declarative_base()
JSON_VARIANT = JSONB().with_variant(JSON(), "sqlite")


class DailyFeatureState(Base):
    __tablename__ = "daily_feature_states"
    instrument_id = Column(BigInteger, ForeignKey("instruments.id", ondelete="CASCADE"), primary_key=True)
    through_date = Column(Date, nullable=False)
    version = Column(Integer, nullable=False)
    payload = Column(Text, nullable=False)
    dirty = Column(Boolean, nullable=False, server_default=text("false"))


class Instrument(Base):
    """ORM mapping for the SQL-managed security-master identity table."""

    __tablename__ = "instruments"
    __table_args__ = (
        CheckConstraint(
            "ticker_canonical IS NULL OR ticker_canonical = UPPER(ticker_canonical)",
            name="ck_instruments_ticker_canonical_upper",
        ),
        CheckConstraint(
            "currency = UPPER(currency)",
            name="ck_instruments_currency_upper",
        ),
        CheckConstraint(
            "delisted_at IS NULL OR listed_at IS NULL OR delisted_at >= listed_at",
            name="ck_instruments_listing_window",
        ),
        Index("idx_instr_exchange", "exchange"),
        Index("idx_instr_ticker", "ticker_canonical"),
        Index("idx_instr_active", "is_active"),
        Index("idx_instr_figi_composite", "composite_figi"),
        Index("idx_instr_cik", "cik"),
        Index(
            "idx_instruments_sic_code",
            "sic_code",
            postgresql_where=text("sic_code IS NOT NULL"),
        ),
    )

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    share_class_figi = Column(Text, nullable=False, unique=True)
    composite_figi = Column(Text)
    cik = Column(Text)
    ticker_canonical = Column(Text)
    exchange = Column(Text, nullable=False)
    mic = Column(Text)
    asset_type = Column(Text, nullable=False, default="CS")
    share_class = Column(Text)
    name = Column(Text)
    currency = Column(Text, nullable=False, default="USD")
    country = Column(Text)
    locale = Column(Text, default="us")
    market = Column(Text, nullable=False, default="stocks")
    sic_code = Column(Text)
    sic_description = Column(Text)
    sic_source = Column(Text)
    sic_asof = Column(DateTime(timezone=True))
    listed_at = Column(Date)
    delisted_at = Column(Date)
    is_active = Column(Boolean, nullable=False, default=True)
    vendor_source = Column(Text, nullable=False, default="massive")
    vendor_payload = Column(JSON_VARIANT, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class InstrumentMarketCap(Base):
    """Latest screening snapshot, not historical point-in-time fundamentals."""

    __tablename__ = "instrument_market_caps"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_market_cap_positive"),
        CheckConstraint("currency IN ('USD', 'CNY')", name="ck_market_cap_currency"),
    )

    instrument_id = Column(BigInteger, ForeignKey("instruments.id"), primary_key=True)
    amount = Column(Numeric(24, 4), nullable=False)
    currency = Column(String(3), nullable=False)
    source = Column(Text, nullable=False)
    data_date = Column(Date)
    retrieved_at = Column(DateTime(timezone=True), nullable=False)
    vendor_payload = Column(JSON_VARIANT, nullable=False)


class StockBasket(Base):
    __tablename__ = "stock_baskets"
    __table_args__ = (
        UniqueConstraint("name", name="uq_stock_baskets_name"),
        CheckConstraint(
            "status IN ('draft', 'active', 'archived')",
            name="ck_stock_baskets_status",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(128), nullable=False)
    description = Column(Text)
    symbols = Column(JSON_VARIANT, nullable=False, default=list)
    status = Column(String(16), nullable=False, default="draft")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class MarketLifecycleReview(Base):
    __tablename__ = "market_lifecycle_reviews"
    __table_args__ = (
        CheckConstraint("kind IN ('rename','halt','sparse','merger_pending')"),
        CheckConstraint("ends_on IS NULL OR ends_on >= starts_on"),
        CheckConstraint("(kind = 'rename') = (successor IS NOT NULL)"),
        CheckConstraint("successor IS NULL OR successor <> symbol"),
        CheckConstraint("length(trim(evidence)) > 0"),
    )

    instrument_id = Column(BigInteger, ForeignKey("instruments.id"), primary_key=True)
    kind = Column(Text, primary_key=True)
    starts_on = Column(Date, primary_key=True)
    ends_on = Column(Date)
    symbol = Column(Text, nullable=False)
    successor = Column(Text)
    share_class_figi = Column(Text, nullable=False)
    evidence = Column(Text, nullable=False)


class StockBasketChange(Base):
    __tablename__ = "stock_basket_changes"
    id = Column(BigInteger, Identity(always=True), primary_key=True)
    basket_id = Column(UUID(as_uuid=True), ForeignKey("stock_baskets.id"), nullable=False)
    changed_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    market = Column(Text, nullable=False)
    through_date = Column(Date, nullable=False)
    trigger_source = Column(Text, nullable=False)
    previous_symbols = Column(JSON_VARIANT, nullable=False)
    next_symbols = Column(JSON_VARIANT, nullable=False)
    renames = Column(JSON_VARIANT, nullable=False)
    __table_args__ = (
        Index("idx_basket_changes_history", basket_id, id.desc()),
        CheckConstraint("market IN ('US','CN')"),
        CheckConstraint("previous_symbols <> next_symbols"),
    )


class Strategy(Base):
    __tablename__ = "strategies"
    __table_args__ = (
        UniqueConstraint("strategy_key", "version", name="uq_strategy_key_version"),
        Index("uq_strategy_current", "strategy_key", unique=True,
              postgresql_where=text("is_current"), sqlite_where=text("is_current = 1")),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    strategy_key = Column(String(128), nullable=False)
    name = Column(String(128), nullable=False)
    strategy_type = Column(String(32), nullable=False)
    params = Column(JSON_VARIANT, nullable=False)
    cur_position = Column(JSON_VARIANT, default=dict)
    status = Column(String(16), nullable=False, default="draft")
    version = Column(Integer, nullable=False, default=1)
    parent_strategy_id = Column(UUID(as_uuid=True), ForeignKey("strategies.id", ondelete="RESTRICT"))
    algorithm_revision = Column(Integer)
    is_current = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    idempotency_key = Column(String(128), unique=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    runs = relationship(
        "StrategyRun",
        back_populates="strategy",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    signals = relationship(
        "Signal",
        back_populates="strategy",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    allocations = relationship(
        "StrategyAllocation",
        back_populates="strategy",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    transactions = relationship(
        "Transaction",
        back_populates="strategy",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class PaperTradingAccount(Base):
    __tablename__ = "paper_trading_accounts"
    __table_args__ = (
        UniqueConstraint("name", name="uq_paper_trading_accounts_name"),
        CheckConstraint(
            "broker IN ('alpaca')",
            name="ck_paper_trading_accounts_broker",
        ),
        CheckConstraint(
            "mode IN ('paper', 'live')",
            name="ck_paper_trading_accounts_mode",
        ),
        CheckConstraint(
            "status IN ('active', 'archived')",
            name="ck_paper_trading_accounts_status",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    broker_account_id = Column(Text, unique=True)
    reconciliation = Column(JSON_VARIANT, nullable=False, default=dict)
    name = Column(String(128), nullable=False)
    broker = Column(String(32), nullable=False, default="alpaca")
    mode = Column(String(16), nullable=False, default="paper")
    api_key_env = Column(String(128), nullable=False, default="ALPACA_API_KEY")
    secret_key_env = Column(String(128), nullable=False, default="ALPACA_SECRET_KEY")
    base_url = Column(String(255), nullable=False, default="https://paper-api.alpaca.markets")
    timeout_seconds = Column(Numeric(10, 4), nullable=False, default=20)
    notes = Column(Text)
    status = Column(String(16), nullable=False, default="active")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    portfolios = relationship(
        "StrategyPortfolio",
        back_populates="paper_account",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class StrategyPortfolio(Base):
    __tablename__ = "strategy_portfolios"
    __table_args__ = (
        UniqueConstraint("name", name="uq_strategy_portfolios_name"),
        CheckConstraint(
            "status IN ('draft', 'active', 'archived')",
            name="ck_strategy_portfolios_status",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    paper_account_id = Column(
        UUID(as_uuid=True),
        ForeignKey("paper_trading_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    project_id = Column(String(64), ForeignKey("research_projects.id", ondelete="RESTRICT"), nullable=True, index=True)
    name = Column(String(64), nullable=False)
    description = Column(Text)
    status = Column(String(16), nullable=False, default="draft")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    paper_account = relationship("PaperTradingAccount", back_populates="portfolios")
    project = relationship("ResearchProject")


class StrategyAllocation(Base):
    __tablename__ = "strategy_allocations"
    __table_args__ = (
        UniqueConstraint(
            "strategy_id",
            "portfolio_name",
            name="uq_strategy_allocations_strategy_portfolio",
        ),
        CheckConstraint(
            "status IN ('draft', 'active', 'archived')",
            name="ck_strategy_allocations_status",
        ),
        CheckConstraint(
            "allocation_pct >= 0 AND allocation_pct <= 1",
            name="ck_strategy_allocations_pct",
        ),
        CheckConstraint(
            "capital_base IS NULL OR capital_base >= 0",
            name="ck_strategy_allocations_capital_base",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    strategy_id = Column(
        UUID(as_uuid=True),
        ForeignKey("strategies.id", ondelete="CASCADE"),
        nullable=False,
    )
    portfolio_name = Column(String(64), nullable=False, default="default")
    allocation_pct = Column(Numeric(12, 8), nullable=False, default=0)
    capital_base = Column(Numeric(20, 8))
    allow_fractional = Column(Integer, nullable=False, default=1)
    auto_run_enabled = Column(Boolean, nullable=False, default=False)
    notes = Column(Text)
    status = Column(String(16), nullable=False, default="draft")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    strategy = relationship("Strategy", back_populates="allocations")


class StrategyVersionEvent(Base):
    """An ordered family journal. The latest movement of each ref defines its tip."""

    __tablename__ = "strategy_version_events"
    id = Column(Integer, primary_key=True)
    strategy_id = Column(UUID(as_uuid=True), ForeignKey("strategies.id", ondelete="RESTRICT"), nullable=False, index=True)
    second_parent_id = Column(UUID(as_uuid=True), ForeignKey("strategies.id", ondelete="RESTRICT"))
    run_id = Column(UUID(as_uuid=True), ForeignKey("strategy_runs.id", ondelete="RESTRICT"))
    action = Column(String(24), nullable=False)
    ref_name = Column(String(64))
    message = Column(String(500), nullable=False)
    request_key = Column(String(128), unique=True, nullable=False)
    request_hash = Column(String(64), nullable=False)
    details = Column(JSON_VARIANT, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class StrategyRun(Base):
    __tablename__ = "strategy_runs"
    __table_args__ = (
        CheckConstraint(
            "mode IN ('backtest', 'paper', 'live')",
            name="ck_strategy_runs_mode",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
            name="ck_strategy_runs_status",
        ),
        CheckConstraint(
            "window_end IS NULL OR window_start IS NULL OR window_end >= window_start",
            name="ck_strategy_runs_window",
        ),
        CheckConstraint(
            "finished_at IS NULL OR started_at IS NULL OR finished_at >= started_at",
            name="ck_strategy_runs_times",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    strategy_id = Column(
        UUID(as_uuid=True),
        ForeignKey("strategies.id", ondelete="CASCADE"),
        nullable=False,
    )
    strategy_version = Column(Integer, nullable=False)
    mode = Column(String(16), nullable=False)
    status = Column(String(16), nullable=False, default="queued")
    requested_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    started_at = Column(DateTime(timezone=True))
    finished_at = Column(DateTime(timezone=True))
    window_start = Column(Date)
    window_end = Column(Date)
    initial_cash = Column(Numeric(20, 8))
    final_equity = Column(Numeric(20, 8))
    benchmark_symbol = Column(Text)
    config_snapshot = Column(JSON_VARIANT, nullable=False, default=dict)
    summary_metrics = Column(JSON_VARIANT, nullable=False, default=dict)
    error_message = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    strategy = relationship("Strategy", back_populates="runs")
    signals = relationship(
        "Signal",
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    transactions = relationship(
        "Transaction",
        back_populates="run",
        passive_deletes=True,
    )
    portfolio_snapshots = relationship(
        "PortfolioSnapshot",
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="PortfolioSnapshot.ts",
    )
    support_resistance_materializations = relationship(
        "SupportResistanceRunMaterialization",
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    support_resistance_events = relationship(
        "SupportResistanceRunEvent",
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    backtest_job = relationship(
        "BacktestJob",
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False,
    )


class BacktestJob(Base):
    """Durable PostgreSQL-backed execution lease for one StrategyRun."""

    __tablename__ = "backtest_jobs"
    __table_args__ = (
        CheckConstraint(
            "source IN ('manual', 'research', 'verification')",
            name="ck_backtest_jobs_source",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
            name="ck_backtest_jobs_status",
        ),
        CheckConstraint("attempt >= 0", name="ck_backtest_jobs_attempt"),
        CheckConstraint("max_attempts >= 1", name="ck_backtest_jobs_max_attempts"),
        Index(
            "idx_backtest_jobs_claim",
            "status",
            "available_at",
            "priority",
            "created_at",
        ),
        Index("idx_backtest_jobs_lease", "status", "lease_expires_at"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id = Column(
        UUID(as_uuid=True),
        ForeignKey("strategy_runs.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    experiment_trial_id = Column(
        UUID(as_uuid=True),
        ForeignKey("experiment_trials.id", ondelete="SET NULL"),
        nullable=True,
    )
    source = Column(String(16), nullable=False, default="manual")
    status = Column(String(16), nullable=False, default="queued")
    priority = Column(Integer, nullable=False, default=0)
    attempt = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=2)
    available_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    claimed_by = Column(Text)
    claimed_at = Column(DateTime(timezone=True))
    heartbeat_at = Column(DateTime(timezone=True))
    lease_expires_at = Column(DateTime(timezone=True))
    cancel_requested_at = Column(DateTime(timezone=True))
    payload = Column(JSON_VARIANT, nullable=False, default=dict)
    progress = Column(JSON_VARIANT, nullable=False, default=dict)
    error_message = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    run = relationship("StrategyRun", back_populates="backtest_job")
    experiment_trial = relationship("ExperimentTrial")


class BacktestWorkerManager(Base):
    """Heartbeat and child-worker state for an on-demand manager instance."""

    __tablename__ = "backtest_worker_managers"
    __table_args__ = (
        CheckConstraint(
            "status IN ('idle', 'starting', 'running', 'backoff', 'standby', 'stopping')",
            name="ck_backtest_worker_managers_status",
        ),
        Index("idx_backtest_worker_managers_heartbeat", "heartbeat_at"),
    )

    manager_id = Column(Text, primary_key=True)
    hostname = Column(Text, nullable=False)
    pid = Column(Integer, nullable=False)
    status = Column(String(16), nullable=False, default="standby")
    is_leader = Column(Boolean, nullable=False, default=False)
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    heartbeat_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    worker_pid = Column(Integer)
    worker_started_at = Column(DateTime(timezone=True))
    last_worker_exit_at = Column(DateTime(timezone=True))
    last_worker_exit_code = Column(Integer)
    next_worker_start_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class MarketDataMaintenanceState(Base):
    """Singleton gate that keeps market-data writes outside strategy execution."""

    __tablename__ = "market_data_maintenance_state"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_market_data_maintenance_state_singleton"),
        CheckConstraint(
            "status IN ('ready', 'draining', 'updating', 'failed')",
            name="ck_market_data_maintenance_state_status",
        ),
        CheckConstraint("validation_scope IN ('full', 'forward_only')", name="ck_market_data_validation_scope"),
    )

    id = Column(Integer, primary_key=True, default=1)
    status = Column(String(16), nullable=False, default="ready")
    validation_scope = Column(String(16), nullable=False, default="full", server_default="full")
    quality_report = Column(JSON_VARIANT, nullable=False, default=dict, server_default="{}")
    owner_token = Column(UUID(as_uuid=True))
    requested_at = Column(DateTime(timezone=True))
    started_at = Column(DateTime(timezone=True))
    finished_at = Column(DateTime(timezone=True))
    error_message = Column(Text)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class SupportResistanceMaterialization(Base):
    __tablename__ = "support_resistance_materializations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('building', 'completed', 'failed')",
            name="ck_support_resistance_materializations_status",
        ),
        CheckConstraint(
            "coverage_end >= coverage_start",
            name="ck_support_resistance_materializations_window",
        ),
        Index(
            "idx_support_resistance_materializations_lookup",
            "algorithm_version",
            "universe_hash",
            "coverage_start",
            "coverage_end",
        ),
        Index(
            "uq_support_resistance_materializations_current_cache_key",
            "cache_key",
            unique=True,
            postgresql_where=text("invalidated_at IS NULL"),
            sqlite_where=text("invalidated_at IS NULL"),
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    cache_key = Column(String(64), nullable=False)
    algorithm_version = Column(String(64), nullable=False)
    detector_params = Column(JSON_VARIANT, nullable=False)
    universe_hash = Column(String(64), nullable=False)
    symbols = Column(JSON_VARIANT, nullable=False, default=list)
    coverage_start = Column(Date, nullable=False)
    coverage_end = Column(Date, nullable=False)
    price_semantics = Column(String(96), nullable=False)
    audit_schema_version = Column(Integer, nullable=False, default=2, server_default="2")
    status = Column(String(16), nullable=False, default="building")
    statistics = Column(JSON_VARIANT, nullable=False, default=dict)
    error_message = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    completed_at = Column(DateTime(timezone=True))
    invalidated_at = Column(DateTime(timezone=True))

    zone_versions = relationship(
        "SupportResistanceZoneVersion",
        back_populates="materialization",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    regime_versions = relationship(
        "SupportResistanceRegimeVersion",
        back_populates="materialization",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    events = relationship(
        "SupportResistanceMaterializationEvent",
        back_populates="materialization",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    run_links = relationship(
        "SupportResistanceRunMaterialization",
        back_populates="materialization",
        passive_deletes=True,
    )


class SupportResistanceZoneVersion(Base):
    __tablename__ = "support_resistance_zone_versions"
    __table_args__ = (
        UniqueConstraint(
            "materialization_id",
            "instrument_id",
            "zone_key",
            "version",
            name="uq_support_resistance_zone_versions_identity",
        ),
        UniqueConstraint(
            "materialization_id",
            "instrument_id",
            "zone_key",
            "effective_from",
            name="uq_support_resistance_zone_versions_effective_from",
        ),
        CheckConstraint("role IN ('support', 'resistance')", name="ck_support_resistance_zone_role"),
        CheckConstraint(
            "status IN ('active', 'expired', 'broken', 'transformed')",
            name="ck_support_resistance_zone_status",
        ),
        CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="ck_support_resistance_zone_window",
        ),
        CheckConstraint(
            "projection_end >= effective_from",
            name="ck_support_resistance_zone_projection_window",
        ),
        CheckConstraint(
            "end_lower_price <= end_center_price AND end_center_price <= end_upper_price",
            name="ck_support_resistance_zone_end_prices",
        ),
        Index(
            "idx_support_resistance_zone_versions_timeline",
            "materialization_id",
            "symbol",
            "zone_key",
            "effective_from",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    materialization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("support_resistance_materializations.id", ondelete="CASCADE"),
        nullable=False,
    )
    instrument_id = Column(
        BigInteger,
        ForeignKey("instruments.id", ondelete="SET NULL"),
    )
    symbol = Column(Text, nullable=False)
    zone_key = Column(String(64), nullable=False)
    version = Column(Integer, nullable=False)
    effective_from = Column(Date, nullable=False)
    effective_to = Column(Date)
    role = Column(String(16), nullable=False)
    status = Column(String(16), nullable=False)
    center_price = Column(Numeric(), nullable=False)
    lower_price = Column(Numeric(), nullable=False)
    upper_price = Column(Numeric(), nullable=False)
    atr_width = Column(Numeric(), nullable=False)
    anchor_session_index = Column(Integer, nullable=False)
    slope_per_session = Column(Numeric(), nullable=False)
    fit_residual_atr = Column(Numeric(20, 10), nullable=False)
    projection_end = Column(Date, nullable=False)
    end_center_price = Column(Numeric(), nullable=False)
    end_lower_price = Column(Numeric(), nullable=False)
    end_upper_price = Column(Numeric(), nullable=False)
    pivot_count = Column(Integer, nullable=False)
    touch_count = Column(Integer, nullable=False)
    source_metadata = Column(JSON_VARIANT, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    materialization = relationship("SupportResistanceMaterialization", back_populates="zone_versions")


class SupportResistanceRegimeVersion(Base):
    __tablename__ = "support_resistance_regime_versions"
    __table_args__ = (
        UniqueConstraint(
            "materialization_id",
            "instrument_id",
            "version",
            name="uq_support_resistance_regime_versions_identity",
        ),
        UniqueConstraint(
            "materialization_id",
            "instrument_id",
            "effective_from",
            name="uq_support_resistance_regime_versions_effective_from",
        ),
        CheckConstraint(
            "regime IN ('uptrend', 'downtrend', 'range', 'transition')",
            name="ck_support_resistance_regime",
        ),
        CheckConstraint("version > 0", name="ck_support_resistance_regime_version"),
        Index(
            "idx_support_resistance_regime_versions_timeline",
            "materialization_id",
            "symbol",
            "effective_from",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    materialization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("support_resistance_materializations.id", ondelete="CASCADE"),
        nullable=False,
    )
    instrument_id = Column(
        BigInteger,
        ForeignKey("instruments.id", ondelete="SET NULL"),
    )
    symbol = Column(Text, nullable=False)
    version = Column(Integer, nullable=False)
    effective_from = Column(Date, nullable=False)
    regime = Column(String(16), nullable=False)
    lower_zone_key = Column(String(64))
    upper_zone_key = Column(String(64))
    reason_code = Column(String(64), nullable=False)
    evidence = Column(JSON_VARIANT, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    materialization = relationship(
        "SupportResistanceMaterialization",
        back_populates="regime_versions",
    )


class SupportResistanceRunMaterialization(Base):
    __tablename__ = "support_resistance_run_materializations"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_support_resistance_run_materializations_run"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id = Column(
        UUID(as_uuid=True),
        ForeignKey("strategy_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    materialization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("support_resistance_materializations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    run = relationship("StrategyRun", back_populates="support_resistance_materializations")
    materialization = relationship("SupportResistanceMaterialization", back_populates="run_links")


class SupportResistanceRunEvent(Base):
    __tablename__ = "support_resistance_run_events"
    __table_args__ = (
        Index(
            "idx_support_resistance_run_events_filter",
            "run_id",
            "symbol",
            "zone_key",
            "event_date",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id = Column(
        UUID(as_uuid=True),
        ForeignKey("strategy_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    materialization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("support_resistance_materializations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    instrument_id = Column(
        BigInteger,
        ForeignKey("instruments.id", ondelete="SET NULL"),
    )
    symbol = Column(Text, nullable=False)
    event_date = Column(Date, nullable=False)
    event_type = Column(String(32), nullable=False)
    zone_key = Column(String(64))
    setup = Column(String(32))
    selected = Column(Boolean, nullable=False, default=False)
    score = Column(Numeric(20, 10))
    posterior_sample_count = Column(Integer)
    lower_price = Column(Numeric())
    upper_price = Column(Numeric())
    payload = Column(JSON_VARIANT, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    run = relationship("StrategyRun", back_populates="support_resistance_events")


class SupportResistanceMaterializationEvent(Base):
    __tablename__ = "support_resistance_materialization_events"
    __table_args__ = (
        Index(
            "idx_support_resistance_materialization_events_filter",
            "materialization_id",
            "symbol",
            "zone_key",
            "event_date",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    materialization_id = Column(
        UUID(as_uuid=True),
        ForeignKey("support_resistance_materializations.id", ondelete="CASCADE"),
        nullable=False,
    )
    instrument_id = Column(
        BigInteger,
        ForeignKey("instruments.id", ondelete="SET NULL"),
    )
    symbol = Column(Text, nullable=False)
    event_date = Column(Date, nullable=False)
    event_type = Column(String(32), nullable=False)
    zone_key = Column(String(64))
    setup = Column(String(32))
    selected = Column(Boolean, nullable=False, default=False)
    score = Column(Numeric(20, 10))
    posterior_sample_count = Column(Integer)
    lower_price = Column(Numeric())
    upper_price = Column(Numeric())
    payload = Column(JSON_VARIANT, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    materialization = relationship(
        "SupportResistanceMaterialization",
        back_populates="events",
    )


class ResearchExperiment(Base):
    __tablename__ = "research_experiments"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_research_experiments_idempotency_key"),
        CheckConstraint(
            "status IN ('queued', 'running', 'waiting_ai', 'completed', 'partially_failed', "
            "'failed', 'cancel_requested', 'cancelled')",
            name="ck_research_experiments_status",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    parent_experiment_id = Column(
        UUID(as_uuid=True),
        ForeignKey("research_experiments.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    study_kind = Column(String(64), nullable=False, default="adaptive_category", index=True)
    research_topic_id = Column(String(64), ForeignKey("research_topics.id"), nullable=False, index=True)
    idempotency_key = Column(String(128), nullable=False)
    status = Column(String(24), nullable=False, default="queued", index=True)
    spec = Column(JSON_VARIANT, nullable=False, default=dict)
    run_manifest = Column(JSON_VARIANT, nullable=False, default=dict)
    progress = Column(JSON_VARIANT, nullable=False, default=dict)
    report = Column(JSON_VARIANT, nullable=False, default=dict)
    error_code = Column(String(64))
    error_message = Column(Text)
    started_at = Column(DateTime(timezone=True))
    finished_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    trials = relationship(
        "ExperimentTrial",
        back_populates="experiment",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ExperimentTrial.ordinal",
    )
    rounds = relationship(
        "ExperimentRound",
        back_populates="experiment",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ExperimentRound.ordinal",
    )
    candidates = relationship(
        "ExperimentCandidate",
        back_populates="experiment",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ExperimentCandidate.params_hash",
    )
    parent_experiment = relationship(
        "ResearchExperiment",
        remote_side=[id],
        back_populates="child_experiments",
    )
    child_experiments = relationship(
        "ResearchExperiment",
        back_populates="parent_experiment",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ResearchExperiment.created_at",
    )


class ExperimentRound(Base):
    __tablename__ = "experiment_rounds"
    __table_args__ = (
        UniqueConstraint("experiment_id", "ordinal", name="uq_experiment_rounds_ordinal"),
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
            name="ck_experiment_rounds_status",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    experiment_id = Column(
        UUID(as_uuid=True),
        ForeignKey("research_experiments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    ordinal = Column(Integer, nullable=False)
    status = Column(String(16), nullable=False, default="queued")
    proposal = Column(JSON_VARIANT, nullable=False, default=dict)
    validation_issues = Column(JSON_VARIANT, nullable=False, default=list)
    result_summary = Column(JSON_VARIANT, nullable=False, default=dict)
    started_at = Column(DateTime(timezone=True))
    finished_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    experiment = relationship("ResearchExperiment", back_populates="rounds")
    candidates = relationship(
        "ExperimentCandidate",
        back_populates="round",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ExperimentCandidate.ordinal",
    )


class ExperimentCandidate(Base):
    __tablename__ = "experiment_candidates"
    __table_args__ = (
        UniqueConstraint("experiment_id", "params_hash", name="uq_experiment_candidates_params_hash"),
        UniqueConstraint("round_id", "ordinal", name="uq_experiment_candidates_round_ordinal"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    experiment_id = Column(
        UUID(as_uuid=True),
        ForeignKey("research_experiments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    round_id = Column(
        UUID(as_uuid=True),
        ForeignKey("experiment_rounds.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    ordinal = Column(Integer, nullable=False)
    is_baseline = Column(Boolean, nullable=False, default=False)
    parameter_overrides = Column(JSON_VARIANT, nullable=False, default=dict)
    params = Column(JSON_VARIANT, nullable=False, default=dict)
    params_hash = Column(String(64), nullable=False)
    rationale = Column(Text)
    aggregate_metrics = Column(JSON_VARIANT, nullable=False, default=dict)
    pareto_rank = Column(Integer)
    promoted_strategy_id = Column(
        UUID(as_uuid=True),
        ForeignKey("strategies.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    experiment = relationship("ResearchExperiment", back_populates="candidates")
    round = relationship("ExperimentRound", back_populates="candidates")
    trials = relationship("ExperimentTrial", back_populates="candidate")
    promoted_strategy = relationship("Strategy", foreign_keys=[promoted_strategy_id])


class ParameterExploration(Base):
    """One exact execution context. Trial ownership stays with the research experiment."""
    __tablename__ = "parameter_explorations"
    key = Column(String(64), primary_key=True)
    trial_id = Column(UUID(as_uuid=True))
    lab = Column(JSON_VARIANT)
    screening = Column(JSON_VARIANT)
    decision = Column(String(12), nullable=False, default="pending")
    reason = Column(Text)
    force_reason = Column(Text)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    __table_args__ = (
        CheckConstraint("decision IN ('pending','keep','reject','review')", name="ck_exploration_decision"),
        CheckConstraint("(lab IS NULL) <> (trial_id IS NULL)", name="ck_exploration_source"),
    )


class ExperimentTrial(Base):
    __tablename__ = "experiment_trials"
    __table_args__ = (
        UniqueConstraint("experiment_id", "trial_key", name="uq_experiment_trials_key"),
        UniqueConstraint("experiment_id", "ordinal", name="uq_experiment_trials_ordinal"),
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
            name="ck_experiment_trials_status",
        ),
        CheckConstraint(
            "sample_kind IN ('in_sample', 'out_of_sample')",
            name="ck_experiment_trials_sample_kind",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    experiment_id = Column(
        UUID(as_uuid=True),
        ForeignKey("research_experiments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    backtest_run_id = Column(
        UUID(as_uuid=True),
        ForeignKey("strategy_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    candidate_id = Column(
        UUID(as_uuid=True),
        ForeignKey("experiment_candidates.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    trial_key = Column(String(64), nullable=False)
    ordinal = Column(Integer, nullable=False)
    status = Column(String(16), nullable=False, default="queued", index=True)
    sample_kind = Column(String(16), nullable=False)
    cost_scenario = Column(String(64), nullable=False)
    params = Column(JSON_VARIANT, nullable=False, default=dict)
    params_hash = Column(String(64), nullable=False)
    window_start = Column(Date, nullable=False)
    window_end = Column(Date, nullable=False)
    cost_config = Column(JSON_VARIANT, nullable=False, default=dict)
    metrics = Column(JSON_VARIANT, nullable=False, default=dict)
    attempt = Column(Integer, nullable=False, default=0)
    error_code = Column(String(64))
    error_message = Column(Text)
    cancel_requested_at = Column(DateTime(timezone=True))
    started_at = Column(DateTime(timezone=True))
    finished_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    experiment = relationship("ResearchExperiment", back_populates="trials")
    candidate = relationship("ExperimentCandidate", back_populates="trials")
    backtest_run = relationship("StrategyRun")


class Signal(Base):
    __tablename__ = "signals"
    __table_args__ = (
        CheckConstraint("signal IN ('BUY', 'SELL', 'HOLD')", name="ck_signals_signal"),
        UniqueConstraint('paper_account_id', 'paper_client_order_id', name='uq_signal_paper_order'),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    paper_account_id = Column(UUID(as_uuid=True), ForeignKey('paper_trading_accounts.id', ondelete='RESTRICT'), index=True)
    paper_client_order_id = Column(String(48))
    run_id = Column(
        UUID(as_uuid=True),
        ForeignKey("strategy_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    strategy_id = Column(
        UUID(as_uuid=True),
        ForeignKey("strategies.id", ondelete="CASCADE"),
        nullable=False,
    )
    instrument_id = Column(
        BigInteger,
        ForeignKey("instruments.id", ondelete="SET NULL"),
        nullable=True,
    )
    ts = Column(DateTime(timezone=True), nullable=False)
    symbol = Column(Text, nullable=False)
    signal = Column(Text, nullable=False)
    score = Column(Numeric(20, 8))
    reason = Column(Text)
    features = Column(JSON_VARIANT, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    run = relationship("StrategyRun", back_populates="signals")
    strategy = relationship("Strategy", back_populates="signals")


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint('paper_account_id', 'order_id', name='uq_transaction_paper_order'),
        CheckConstraint("side IN ('BUY', 'SELL')", name="ck_transactions_side"),
        CheckConstraint("qty > 0", name="ck_transactions_qty"),
        CheckConstraint("price >= 0", name="ck_transactions_price"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    paper_account_id = Column(UUID(as_uuid=True), ForeignKey('paper_trading_accounts.id', ondelete='RESTRICT'))
    strategy_id = Column(
        UUID(as_uuid=True),
        ForeignKey("strategies.id", ondelete="CASCADE"),
        nullable=False,
    )
    run_id = Column(
        UUID(as_uuid=True),
        ForeignKey("strategy_runs.id", ondelete="SET NULL"),
    )
    instrument_id = Column(
        BigInteger,
        ForeignKey("instruments.id", ondelete="SET NULL"),
        nullable=True,
    )
    ts = Column(DateTime(timezone=True), nullable=False)
    symbol = Column(Text, nullable=False)
    side = Column(Text, nullable=False)
    qty = Column(Numeric(), nullable=False)
    price = Column(Numeric(20, 8), nullable=False)
    fee = Column(Numeric(20, 8), default=0)
    order_id = Column(Text)
    meta = Column(JSON_VARIANT, nullable=False, default=dict)

    strategy = relationship("Strategy", back_populates="transactions")
    run = relationship("StrategyRun", back_populates="transactions")


class PortfolioSnapshot(Base):
    __tablename__ = "portfolio_snapshots"
    __table_args__ = (
        UniqueConstraint("run_id", "ts", name="uq_portfolio_snapshots_run_ts"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id = Column(
        UUID(as_uuid=True),
        ForeignKey("strategy_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    ts = Column(DateTime(timezone=True), nullable=False)
    cash = Column(Numeric(20, 8), nullable=False)
    equity = Column(Numeric(20, 8), nullable=False)
    gross_exposure = Column(Numeric(20, 8), default=0)
    net_exposure = Column(Numeric(20, 8), default=0)
    drawdown = Column(Numeric(20, 8))
    positions = Column(JSON_VARIANT, nullable=False, default=dict)
    metrics = Column(JSON_VARIANT, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    run = relationship("StrategyRun", back_populates="portfolio_snapshots")


# Signal Center owns observations and assets independently of trading runs.
class SignalScanPlan(Base):
    __tablename__ = "signal_scan_plans"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(128), nullable=False)
    market = Column(String(2), nullable=False)
    universe_mode = Column(String(8), nullable=False, default="basket", server_default="basket")
    basket_id = Column(UUID(as_uuid=True))
    version_policy = Column(String(8), nullable=False, default="fixed", server_default="fixed")
    strategies = Column(JSON_VARIANT, nullable=False)
    language = Column(String(5), nullable=False, default="zh-CN")
    recipients = Column(JSON_VARIANT, nullable=False, default=list)
    retention_sessions = Column(Integer, nullable=False, default=20)
    enabled = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime_utc())
    updated_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime_utc())
    __table_args__ = (CheckConstraint("market IN ('US','CN')"), CheckConstraint("retention_sessions > 0"),
        CheckConstraint("universe_mode IN ('market','basket')", name="ck_signal_plan_universe_mode"),
        CheckConstraint("version_policy IN ('fixed','current')", name="ck_signal_plan_version_policy"),
        CheckConstraint("(universe_mode = 'basket' AND basket_id IS NOT NULL) OR (universe_mode = 'market' AND basket_id IS NULL)", name="ck_signal_plan_basket"))


def datetime_utc():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)


class SignalJobColumns:
    status = Column(String(24), nullable=False, default="queued", index=True)
    attempts = Column(Integer, nullable=False, default=0)
    claimed_by = Column(String(128))
    lease_expires_at = Column(DateTime(timezone=True))
    error = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
    finished_at = Column(DateTime(timezone=True))


class SignalScanRun(SignalJobColumns, Base):
    __tablename__ = "signal_scan_runs"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_id = Column(UUID(as_uuid=True))
    request_key = Column(String(128), nullable=False, unique=True)
    name = Column(String(128), nullable=False)
    market = Column(String(2), nullable=False)
    session_date = Column(Date, nullable=False, index=True)
    manifest = Column(JSON_VARIANT, nullable=False)
    coverage = Column(JSON_VARIANT, nullable=False, default=dict)
    assets = Column(JSON_VARIANT, nullable=False, default=dict)
    purged_at = Column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("plan_id", "session_date", name="uq_signal_schedule_session"),)


class SignalScanStrategyRun(Base):
    __tablename__ = "signal_scan_strategy_runs"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scan_id = Column(UUID(as_uuid=True), ForeignKey("signal_scan_runs.id"), nullable=False, index=True)
    strategy_id = Column(UUID(as_uuid=True), nullable=False)
    strategy_type = Column(String(32), nullable=False)
    version = Column(Integer, nullable=False)
    params_hash = Column(String(64), nullable=False)
    algorithm_revision = Column(String(64), nullable=False)
    runtime = Column(JSON_VARIANT, nullable=False)
    status = Column(String(24), nullable=False, default="queued")
    coverage = Column(JSON_VARIANT, nullable=False, default=dict)
    error = Column(Text)
    __table_args__ = (UniqueConstraint("scan_id", "strategy_id", name="uq_signal_strategy_instance"),)


class SignalObservation(Base):
    __tablename__ = "signal_observations"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scan_id = Column(UUID(as_uuid=True), ForeignKey("signal_scan_runs.id"), nullable=False, index=True)
    strategy_run_id = Column(UUID(as_uuid=True), ForeignKey("signal_scan_strategy_runs.id"), nullable=False, index=True)
    instrument_id = Column(BigInteger, nullable=False, index=True)
    symbol_as_of = Column(String(64), nullable=False)
    session_date = Column(Date, nullable=False)
    confirmed_at = Column(DateTime(timezone=True))
    event_type = Column(String(128), nullable=False)
    event_kind = Column(String(16), nullable=False)
    direction = Column(String(16))
    event_key = Column(String(64), nullable=False)
    passes_signal_filters = Column(Boolean, nullable=False)
    strength = Column(JSON_VARIANT)
    strategy_rank = Column(Integer)
    evidence = Column(JSON_VARIANT, nullable=False)
    snapshot_ref = Column(String(64), nullable=False)
    __table_args__ = (UniqueConstraint("strategy_run_id", "event_key", name="uq_signal_observation_event"),)


class SignalReport(SignalJobColumns, Base):
    __tablename__ = "signal_reports"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scan_id = Column(UUID(as_uuid=True), ForeignKey("signal_scan_runs.id"), nullable=False, index=True)
    request_key = Column(String(128), nullable=False, unique=True)
    language = Column(String(5), nullable=False)
    automatic = Column(Boolean, nullable=False, default=False)
    document = Column(JSON_VARIANT)
    assets = Column(JSON_VARIANT, nullable=False, default=dict)
    render_errors = Column(JSON_VARIANT, nullable=False, default=dict)
    published_at = Column(DateTime(timezone=True))
    expires_at = Column(DateTime(timezone=True))
    retention_sessions = Column(Integer)
    retention_reason = Column(String(128))
    expired_at = Column(DateTime(timezone=True))
    summary = Column(JSON_VARIANT, nullable=False, default=dict)


class SignalReportRenderJob(SignalJobColumns, Base):
    __tablename__ = "signal_report_render_jobs"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    report_id = Column(UUID(as_uuid=True), ForeignKey("signal_reports.id"), nullable=False, unique=True)


class SignalReportDelivery(SignalJobColumns, Base):
    __tablename__ = "signal_report_deliveries"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    report_id = Column(UUID(as_uuid=True), ForeignKey("signal_reports.id"), nullable=False, index=True)
    recipient = Column(String(320), nullable=False)
    __table_args__ = (UniqueConstraint("report_id", "recipient", name="uq_signal_report_recipient"),)


class SignalMarketSession(Base):
    __tablename__ = "signal_market_sessions"
    market = Column(String(2), primary_key=True)
    session_date = Column(Date, primary_key=True)
    is_open = Column(Boolean, nullable=False)
    opens_at = Column(DateTime(timezone=True))
    closes_at = Column(DateTime(timezone=True))
    source = Column(String(64), nullable=False)
    fetched_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class SignalDataReady(Base):
    __tablename__ = "signal_data_ready"
    market = Column(String(2), primary_key=True)
    session_date = Column(Date, primary_key=True)
    version = Column(String(64), nullable=False)
    coverage = Column(JSON_VARIANT, nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
    valid = Column(Boolean, nullable=False, default=True)


# Research is owned by Quant; external AI sessions are never workflow identity.
class ResearchProject(Base):
    __tablename__ = "research_projects"
    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    is_independent = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    name = Column(String(160), nullable=False)
    goal = Column(Text, nullable=False)
    background = Column(Text, nullable=False, default="")
    scope = Column(Text, nullable=False, default="")
    revision = Column(Integer, nullable=False, default=1)
    current_summary_id = Column(String(64))
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc, onupdate=datetime_utc)
    archived_at = Column(DateTime(timezone=True))


class ResearchProjectSummary(Base):
    __tablename__ = "research_project_summaries"
    __table_args__ = (UniqueConstraint("project_id", "revision", name="uq_project_summary_revision"),
                     UniqueConstraint("turn_id", name="uq_project_summary_turn"))
    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(String(64), ForeignKey("research_projects.id"), nullable=False, index=True)
    revision = Column(Integer, nullable=False)
    project_revision = Column(Integer, nullable=False)
    turn_id = Column(String(64), ForeignKey("codex_turns.id"), nullable=False)
    content = Column(JSON_VARIANT, nullable=False)
    sources = Column(JSON_VARIANT, nullable=False)
    evidence_fingerprint = Column(String(64), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class ResearchTaskDraft(Base):
    __tablename__ = "research_task_drafts"
    __table_args__ = (CheckConstraint("research_kind IN ('new_strategy','improve_strategy','diagnosis','signal_effectiveness','strategy_comparison')", name="ck_task_draft_kind"),)
    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(String(64), ForeignKey("research_projects.id"), nullable=False, index=True)
    # Keep the original conversation address stable when an independent draft moves.
    assigned_project_id = Column(String(64), ForeignKey("research_projects.id"))
    source_topic_id = Column(String(64), ForeignKey("research_topics.id"))
    config_id = Column(String(64), ForeignKey("codex_configurations.id"))
    revision = Column(Integer, nullable=False, default=1)
    research_kind = Column(String(24))
    subjects = Column(JSON_VARIANT, nullable=False, default=list)
    initial_text = Column(Text, nullable=False)
    proposal = Column(JSON_VARIANT)
    generated_by_turn_id = Column(String(64), ForeignKey("codex_turns.id"))
    promoted_by_turn_id = Column(String(64), ForeignKey("codex_turns.id"))
    topic_id = Column(String(64), ForeignKey("research_topics.id"), unique=True)
    initial_turn_id = Column(String(64), ForeignKey("codex_turns.id"), unique=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc, onupdate=datetime_utc)


class ResearchTopic(Base):
    __tablename__ = "research_topics"
    __table_args__ = (CheckConstraint("status IN ('draft','planning','running','waiting_ai','waiting_user','completed','cancelled')", name="ck_research_topic_status"),)
    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    title = Column(String(160), nullable=False)
    project_id = Column(String(64), ForeignKey("research_projects.id"), nullable=False, index=True)
    creation_context = Column(JSON_VARIANT, nullable=False, default=dict)
    research_kind = Column(String(24), nullable=False)
    baseline_strategy_id = Column(UUID(as_uuid=True), ForeignKey("strategies.id", ondelete="RESTRICT"))
    baseline_snapshot = Column(JSON_VARIANT)
    question = Column(Text, nullable=False)
    hypothesis = Column(Text)
    status = Column(String(24), nullable=False, default="planning", index=True)
    current_plan_id = Column(String(64))
    source = Column(JSON_VARIANT, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc, onupdate=datetime_utc)
    closed_at = Column(DateTime(timezone=True))


class ResearchPlan(Base):
    __tablename__ = "research_plans"
    __table_args__ = (UniqueConstraint("topic_id", "revision", name="uq_research_plan_revision"),)
    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    topic_id = Column(String(64), ForeignKey("research_topics.id"), nullable=False, index=True)
    revision = Column(Integer, nullable=False)
    spec = Column(JSON_VARIANT, nullable=False)
    snapshot = Column(JSON_VARIANT, nullable=False)
    approved_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class ResearchStep(Base):
    __tablename__ = "research_steps"
    __table_args__ = (
        UniqueConstraint("plan_id", "sequence", name="uq_research_step_sequence"),
        CheckConstraint("status IN ('pending','ready','running','waiting_external','completed','failed','cancelled','blocked')", name="ck_research_step_status"),
    )
    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    topic_id = Column(String(64), ForeignKey("research_topics.id"), nullable=False, index=True)
    plan_id = Column(String(64), ForeignKey("research_plans.id"), nullable=False)
    sequence = Column(Integer, nullable=False)
    step_type = Column(String(32), nullable=False)
    executor_type = Column(String(32), nullable=False)
    status = Column(String(24), nullable=False, default="pending")
    experiment_id = Column(UUID(as_uuid=True), ForeignKey("research_experiments.id"), unique=True)
    input_manifest = Column(JSON_VARIANT, nullable=False, default=dict)
    output_manifest = Column(JSON_VARIANT, nullable=False, default=dict)
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    error_code = Column(String(64))
    error_detail = Column(Text)


class AITask(Base):
    __tablename__ = "ai_tasks"
    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    topic_id = Column(String(64), ForeignKey("research_topics.id"), nullable=False, index=True)
    step_id = Column(String(64), ForeignKey("research_steps.id"))
    task_type = Column(String(32), nullable=False)
    executor_type = Column(String(32), nullable=False, default="external_codex")
    status = Column(String(24), nullable=False, default="waiting_external")
    version = Column(Integer, nullable=False, default=1)
    context_manifest = Column(JSON_VARIANT, nullable=False, default=dict)
    requested_output_schema = Column(JSON_VARIANT, nullable=False)
    result = Column(JSON_VARIANT)
    error = Column(JSON_VARIANT)
    retry_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
    completed_at = Column(DateTime(timezone=True))


class ResearchConclusion(Base):
    __tablename__ = "research_conclusions"
    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    topic_id = Column(String(64), ForeignKey("research_topics.id"), nullable=False, unique=True)
    task_id = Column(String(64), ForeignKey("ai_tasks.id"), nullable=False)
    text = Column(Text, nullable=False)
    evidence_refs = Column(JSON_VARIANT, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class ResearchOperation(Base):
    __tablename__ = "research_operations"
    id = Column(String(64), primary_key=True)
    request_hash = Column(String(64), nullable=False)
    result = Column(JSON_VARIANT, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class ResearchAudit(Base):
    __tablename__ = "research_audit"
    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    topic_id = Column(String(64), index=True)
    ai_task_id = Column(String(64))
    tool = Column(String(80), nullable=False)
    arguments_hash = Column(String(64), nullable=False)
    result_status = Column(String(24), nullable=False)
    duration_ms = Column(Integer, nullable=False)
    error_code = Column(String(64))
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class ResearchPortfolioRun(Base):
    __tablename__ = "research_portfolio_runs"
    __table_args__ = (
        CheckConstraint("status IN ('queued','running','completed','failed','cancelled')",
                        name="ck_research_portfolio_status"),
        Index("ix_portfolio_dispatch", "status", "created_at"),
    )
    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    request_key = Column(String(128), unique=True, nullable=False)
    source_id = Column(String(64), ForeignKey("research_portfolio_runs.id"))
    status = Column(String(16), nullable=False, default="queued")
    spec = Column(JSON_VARIANT, nullable=False)
    snapshot = Column(JSON_VARIANT, nullable=False)
    inputs = Column(String(64))
    result = Column(JSON_VARIANT)
    progress = Column(Integer, nullable=False, default=0)
    error_code = Column(String(64))
    error_detail = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc, onupdate=datetime_utc)


class ResearchWorkerHeartbeat(Base):
    __tablename__ = "research_worker_heartbeat"
    id = Column(Integer, primary_key=True)
    updated_at = Column(DateTime(timezone=True), nullable=False)
    snapshot = Column(JSON_VARIANT, nullable=False)


class CodexConversation(Base):
    __tablename__ = "codex_conversations"
    __table_args__ = (CheckConstraint("(topic_id IS NOT NULL AND project_id IS NULL AND knowledge_id IS NULL AND id = topic_id) OR (project_id IS NOT NULL AND topic_id IS NULL AND knowledge_id IS NULL AND id = project_id) OR (knowledge_id IS NOT NULL AND topic_id IS NULL AND project_id IS NULL AND id = knowledge_id)", name="ck_codex_conversation_owner"),)
    id = Column(String(64), primary_key=True)
    topic_id = Column(String(64), ForeignKey("research_topics.id"), unique=True)
    project_id = Column(String(64), ForeignKey("research_projects.id"), unique=True)
    knowledge_id = Column(String(64), ForeignKey('knowledge_workspaces.id'), unique=True)
    context_fingerprint = Column(String(64))
    thread_id = Column(String(128), unique=True)
    driver = Column(String(24), nullable=False, default="platform_codex")
    generation = Column(Integer, nullable=False, default=1)
    config_id = Column(String(64))
    approved_config_id = Column(String(64))
    approved_plan_id = Column(String(64), ForeignKey("research_plans.id"))
    paused = Column(Boolean, nullable=False, default=True)
    block_reason = Column(String(80))
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class CodexConfiguration(Base):
    __tablename__ = "codex_configurations"
    __table_args__ = (
        UniqueConstraint("conversation_id", "revision", name="uq_codex_config_revision"),
        CheckConstraint("max_auto_tokens IS NULL OR max_auto_tokens > 0", name="ck_codex_auto_tokens_positive"),
    )
    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    conversation_id = Column(String(64), ForeignKey("codex_conversations.id"), nullable=False, index=True)
    revision = Column(Integer, nullable=False)
    model = Column(String(128), nullable=False)
    effort = Column(String(24), nullable=False)
    max_auto_turns = Column(Integer, nullable=False)
    max_auto_tokens = Column(BigInteger, nullable=True)
    timeout_seconds = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class CodexTurn(Base):
    __tablename__ = "codex_turns"
    __table_args__ = (
        UniqueConstraint("ai_task_id", "task_version", name="uq_codex_task_attempt"),
        CheckConstraint("status IN ('queued','dispatching','running','completed','failed','interrupted','uncertain','cancelled')", name="ck_codex_turn_status"),
    )
    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    conversation_id = Column(String(64), ForeignKey("codex_conversations.id"), nullable=False, index=True)
    config_id = Column(String(64), ForeignKey("codex_configurations.id"), nullable=False)
    plan_id = Column(String(64), ForeignKey("research_plans.id"))
    ai_task_id = Column(String(64), ForeignKey("ai_tasks.id"))
    task_version = Column(Integer)
    generation = Column(Integer, nullable=False)
    kind = Column(String(16), nullable=False, default="chat")
    status = Column(String(24), nullable=False, default="queued", index=True)
    context_manifest = Column(JSON_VARIANT, nullable=False, default=dict)
    user_text = Column(Text, nullable=False)
    assistant_text = Column(Text, nullable=False, default="")
    remote_turn_id = Column(String(128))
    effective_model = Column(String(128))
    effective_effort = Column(String(24))
    usage = Column(JSON_VARIANT)
    error_code = Column(String(80))
    interrupt_requested = Column(Boolean, nullable=False, default=False)
    lease_until = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))


class CodexEvent(Base):
    __tablename__ = "codex_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String(64), ForeignKey("codex_conversations.id"), nullable=False, index=True)
    turn_id = Column(String(64), ForeignKey("codex_turns.id"))
    kind = Column(String(48), nullable=False)
    payload = Column(JSON_VARIANT, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class CodexRuntime(Base):
    __tablename__ = "codex_runtime"
    id = Column(Integer, primary_key=True)
    snapshot = Column(JSON_VARIANT, nullable=False, default=dict)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)


class CodexCommand(Base):
    __tablename__ = "codex_commands"
    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    method = Column(String(32), nullable=False)
    status = Column(String(24), nullable=False, default="queued")
    result = Column(JSON_VARIANT)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)

# Register additive research context tables for explicit schema tools and test databases.
from src.research import context_models as _research_context_models  # noqa: E402,F401
from src.research import context_file_models as _research_context_file_models  # noqa: E402,F401
from src.models import corporate_actions as _corporate_action_models  # noqa: E402,F401
from src.knowledge import models as _knowledge_models  # noqa: E402,F401
from src.event_risk import models as _event_risk_models  # noqa: E402,F401
from src.research import project_asset_models as _project_asset_models  # noqa: E402,F401


class ResearchRetention(Base):
    """An immutable reason for retaining a candidate matrix or one exact run."""
    __tablename__ = "research_retention"
    __table_args__ = (CheckConstraint("(candidate_id IS NULL) <> (run_id IS NULL)"),)
    id = Column(String(64), primary_key=True)
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("experiment_candidates.id", ondelete="RESTRICT"), index=True)
    run_id = Column(UUID(as_uuid=True), ForeignKey("strategy_runs.id", ondelete="RESTRICT"), index=True)
    source = Column(String(16), nullable=False)
    reason = Column(Text, nullable=False)
    evidence = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=datetime_utc)
