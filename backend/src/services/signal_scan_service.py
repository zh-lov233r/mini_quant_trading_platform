"""Market-only scans. No imports from backtest execution, paper, or broker services."""
from __future__ import annotations
from collections import Counter
from datetime import date, datetime, timezone
import json
import math
import os
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL

import quant_kernel
from sqlalchemy import select, text, bindparam, or_
from sqlalchemy.orm import Session

from src.models.tables import (Instrument, StockBasket, Strategy, SignalScanPlan, SignalScanRun,
    SignalScanStrategyRun, SignalObservation, SignalDataReady, SignalMarketSession, SignalReport, MarketDataMaintenanceState)
from src.schemas.signals import ScanCreate, PlanCreate
from src.services.execution_profile_service import bind_profile_calendar, load_profile_market, profile_regime
from src.services.feature_snapshot_sql import FEATURE_SNAPSHOT_PROJECTION_SQL
from src.services.prepared_dataset_service import build_in_memory_prepared_dataset
from src.services.strategy_registry import build_runtime_payload, required_feature_keys, build_strategy_catalog, normalize_strategy_params
from src.services.market_data_maintenance_service import assert_market_data_submission_allowed, acquire_market_data_read_lock
from src.services.signal_report_assets import put_json, digest, json_value

TERMINAL = {"completed", "partial", "failed"}
CATALOG = {x["strategy_type"]: x for x in build_strategy_catalog()}
CHART_SESSIONS = 1000


def strategy_snapshot(row: Strategy) -> dict:
    if row.status == "archived":
        raise ValueError(f"strategy_archived: {row.strategy_key}")
    runtime = build_runtime_payload(row)
    runtime["algorithm_revision"] = row.algorithm_revision
    return json_value(runtime)


def strategy_snapshots(db: Session, ids: list[UUID]) -> list[dict]:
    rows = {row.id: row for row in db.scalars(select(Strategy).where(Strategy.id.in_(ids)))}
    if len(rows) != len(ids):
        raise ValueError("strategy not found")
    return [strategy_snapshot(rows[identity]) for identity in ids]


def instrument_market(row: Instrument) -> str | None:
    return {"USD": "US", "CNY": "CN"}.get(row.currency)


def members(db: Session, basket_id: UUID | None, market: str, *, universe_mode="basket", session: date | None = None) -> list[dict]:
    if universe_mode == "market":
        session = session or datetime.now(timezone.utc).date()
        rows = list(db.scalars(select(Instrument).where(
            Instrument.currency == {"US": "USD", "CN": "CNY"}[market],
            Instrument.locale == market.lower(), Instrument.market == "stocks", Instrument.asset_type == "CS",
            or_(Instrument.listed_at.is_(None), Instrument.listed_at <= session),
            or_(Instrument.delisted_at.is_(None), Instrument.delisted_at >= session),
            or_(Instrument.is_active.is_(True), Instrument.delisted_at.is_not(None)))))
        if not rows:
            raise ValueError("market_universe_empty: no date-valid common stocks in the local directory")
    else:
        basket = db.get(StockBasket, basket_id)
        if basket is None:
            raise ValueError("stock basket not found")
        rows = list(db.scalars(select(Instrument).where(Instrument.ticker_canonical.in_(basket.symbols))))
        if len(rows) != len(set(basket.symbols)) or not rows:
            raise ValueError("basket contains unresolved instruments or is empty")
        if any(instrument_market(r) != market for r in rows):
            raise ValueError("a scan must contain instruments from one market")
    return [dict(instrument_id=r.id, symbol=r.ticker_canonical, name=r.name, exchange=r.exchange,
                 asset_type=r.asset_type) for r in sorted(rows, key=lambda r:r.id)]


def validate_strategy_market(db: Session, runtime: dict, market: str) -> None:
    if market != "US" and profile_regime(runtime["params"]):
        raise ValueError("cross_market_filter_unsupported: SPY execution profiles require the US market")
    risk = runtime["params"]["risk"]
    if runtime["strategy_type"] == "support_resistance" and risk["market_filter_enabled"]:
        symbol = risk["market_filter_symbol"]
        benchmark = db.scalar(select(Instrument).where(Instrument.ticker_canonical == symbol))
        if benchmark is None:
            raise ValueError(f"market_filter_unavailable: {symbol}")
        if instrument_market(benchmark) != market:
            raise ValueError(f"cross_market_filter_unsupported: {symbol} is not in {market}")


def resolve_plan_strategies(db: Session, plan: SignalScanPlan) -> list[dict]:
    if plan.version_policy == "current":
        keys = [selection["strategy_key"] for selection in plan.strategies]
        # A single statement sees one coherent set of family selections during concurrent switches.
        rows = {row.strategy_key: row for row in db.scalars(select(Strategy).where(
            Strategy.strategy_key.in_(keys), Strategy.is_current.is_(True)))}
        for key in keys:
            if key not in rows:
                raise ValueError(f"current_strategy_missing: {key}")
        runtimes = [strategy_snapshot(rows[key]) for key in keys]
    else:
        runtimes = plan.strategies
    for runtime in runtimes:
        descriptor = CATALOG.get(runtime["strategy_type"])
        if descriptor is None or str(runtime.get("algorithm_revision", descriptor["algorithm_revision"])) != str(descriptor["algorithm_revision"]):
            raise ValueError(f"algorithm_revision_unavailable: {runtime['strategy_key']}")
        normalize_strategy_params(runtime["strategy_type"], runtime["params"])
        validate_strategy_market(db, runtime, plan.market)
    return runtimes


def plan_values(db: Session, payload: PlanCreate) -> dict:
    from src.services.signal_report_delivery import validate_smtp
    members(db, payload.basket_id, payload.market, universe_mode=payload.universe_mode)
    if payload.enabled:
        validate_smtp(payload.recipients)
    strategies = ([dict(strategy_key=key) for key in payload.strategy_keys] if payload.version_policy == "current"
                  else strategy_snapshots(db, payload.strategy_ids))
    values = dict(name=payload.name, market=payload.market, basket_id=payload.basket_id,
        universe_mode=payload.universe_mode, version_policy=payload.version_policy,
        strategies=strategies, language=payload.language,
        recipients=payload.recipients, retention_sessions=payload.retention_sessions, enabled=payload.enabled)
    resolve_plan_strategies(db, SignalScanPlan(**values))
    return values


def create_plan(db: Session, payload: PlanCreate) -> SignalScanPlan:
    row = SignalScanPlan(**plan_values(db, payload))
    db.add(row); db.flush()
    return row


def update_plan(db: Session, row: SignalScanPlan, payload: PlanCreate) -> SignalScanPlan:
    for key, value in plan_values(db, payload).items():
        setattr(row, key, value)
    row.updated_at = datetime.now(timezone.utc)
    db.flush()
    return row


def closed_market_session(db: Session, market: str, session: date) -> SignalMarketSession:
    row = db.get(SignalMarketSession, (market, session))
    if row is None or not row.is_open or not row.opens_at or not row.closes_at or not row.source:
        raise ValueError("market_calendar_unavailable: a verified open session is required")
    opening = row.opens_at.replace(tzinfo=timezone.utc) if row.opens_at.tzinfo is None else row.opens_at
    closing = row.closes_at.replace(tzinfo=timezone.utc) if row.closes_at.tzinfo is None else row.closes_at
    if closing <= opening or closing > datetime.now(timezone.utc):
        raise ValueError("market_session_not_closed: wait for the verified market close")
    return row


def latest_ready(db: Session, market: str) -> SignalDataReady | None:
    return db.scalar(select(SignalDataReady).where(SignalDataReady.market == market, SignalDataReady.valid.is_(True))
                     .order_by(SignalDataReady.session_date.desc()).limit(1))


def plan_status(db: Session, plan: SignalScanPlan) -> dict:
    scan = db.execute(select(SignalScanRun.id, SignalScanRun.status, SignalScanRun.error, SignalScanRun.session_date)
        .where(SignalScanRun.plan_id == plan.id)
        .order_by(SignalScanRun.session_date.desc(), SignalScanRun.created_at.desc()).limit(1)).first()
    result = dict(runtime_status="waiting_data", runtime_reason=None,
        last_scan_id=scan.id if scan else None, last_session_date=scan.session_date if scan else None)
    if scan and scan.status in ("queued", "running"):
        return {**result, "runtime_status": scan.status, "runtime_reason": scan.error}
    if not plan.enabled:
        return {**result, "runtime_status": "disabled"}
    if os.getenv("SIGNAL_SCAN_SCHEDULER_ENABLED", "false").lower() != "true":
        return {**result, "runtime_status": "blocked", "runtime_reason": "SIGNAL_SCAN_SCHEDULER_ENABLED=false"}
    try:
        resolve_plan_strategies(db, plan)
        if plan.universe_mode == "basket":
            members(db, plan.basket_id, plan.market)
        from src.services.signal_report_delivery import validate_smtp
        validate_smtp(plan.recipients)
    except ValueError as exc:
        return {**result, "runtime_status": "blocked", "runtime_reason": str(exc)}
    ready = latest_ready(db, plan.market)
    if ready is None:
        return {**result, "runtime_reason": "market_data_not_ready"}
    state = db.get(MarketDataMaintenanceState, 1)
    if state is None or state.status != "ready" or state.validation_scope != "full":
        return {**result, "runtime_reason": "market_data_not_ready: full market validation is required"}
    try:
        closed_market_session(db, plan.market, ready.session_date)
    except ValueError as exc:
        return {**result, "runtime_reason": str(exc)}
    if not scan or scan.session_date != ready.session_date:
        return result
    report = db.execute(select(SignalReport.published_at, SignalReport.status, SignalReport.error)
        .where(SignalReport.scan_id == scan.id, SignalReport.automatic.is_(True))
        .order_by(SignalReport.created_at.desc()).limit(1)).first()
    status = scan.status if scan.status in ("failed", "partial") else "published" if report and report.published_at else "running"
    reason = scan.error
    if report and report.status == "failed":
        status, reason = "failed", report.error
    return {**result, "runtime_status": status, "runtime_reason": reason}


def enqueue_scan(db: Session, payload: ScanCreate, request_key: str, *, plan: SignalScanPlan | None = None) -> SignalScanRun:
    existing = db.scalar(select(SignalScanRun).where(SignalScanRun.request_key == request_key))
    if existing:
        return existing
    assert_market_data_submission_allowed(db)
    session = payload.session_date
    ready = latest_ready(db, payload.market)
    if session is None:
        if ready is None:
            raise ValueError("no completed market session; choose an explicit historical date")
        session = ready.session_date
    if session > datetime.now(timezone.utc).date():
        raise ValueError("future session is not allowed")
    selected_ready = db.get(SignalDataReady, (payload.market, session))
    if plan:
        if selected_ready is None or not selected_ready.valid:
            raise ValueError("market_data_not_ready: automatic scans require valid market completion")
        closed_market_session(db, payload.market, session)
    frozen_members = members(db, payload.basket_id, payload.market, universe_mode=payload.universe_mode, session=session)
    if payload.basket_id:
        from src.services.market_lifecycle_service import require_live_members
        from src.services.stock_basket_service import SYSTEM_BASKET_NAMES
        basket = db.get(StockBasket, payload.basket_id)
        require_live_members(db, [row["symbol"] for row in frozen_members], session,
                             system_pool=basket.name in SYSTEM_BASKET_NAMES)
    runtimes = resolve_plan_strategies(db, plan) if plan else strategy_snapshots(db, payload.strategy_ids)
    for runtime in runtimes:
        validate_strategy_market(db, runtime, payload.market)
    states = load_profile_market(db, session, session) if any(profile_regime(r["params"]) for r in runtimes) else {}
    runtimes = [bind_profile_calendar(r, states, expected_days=[session]) for r in runtimes]
    manifest = dict(schema_version=1, members=frozen_members, basket_id=str(payload.basket_id) if payload.basket_id else None,
        universe_mode=payload.universe_mode, version_policy=plan.version_policy if plan else "fixed",
        strategies=runtimes, session_date=session.isoformat(), market=payload.market,
        data_version=selected_ready.version if selected_ready and selected_ready.valid else None,
        member_snapshot_at=datetime.now(timezone.utc).isoformat(),
        price_semantics="forward_adjusted_per_field_fallback_unadjusted",
        initialization="all_available_history_through_session", chart_sessions=CHART_SESSIONS,
        plan=None if plan is None else dict(id=str(plan.id), recipients=plan.recipients,
            retention_sessions=plan.retention_sessions, language=plan.language))
    scan = SignalScanRun(id=uuid4(), plan_id=plan.id if plan else None, request_key=request_key,
        name=payload.name, market=payload.market, session_date=session, manifest=manifest)
    db.add(scan)
    for runtime in runtimes:
        kind = runtime["strategy_type"]
        db.add(SignalScanStrategyRun(scan_id=scan.id, strategy_id=UUID(runtime["strategy_id"]),
            strategy_type=kind, version=runtime["version"], params_hash=digest(runtime["params"]),
            algorithm_revision=str(CATALOG[kind]["algorithm_revision"]), runtime=runtime))
    db.flush()
    return scan


HISTORY_SQL = f"""SELECT i.id AS instrument_id,
    COALESCE((SELECT sh.symbol FROM symbol_history sh WHERE sh.instrument_id=i.id
      AND sh.valid_from <= bars.dt_ny AND (sh.valid_to IS NULL OR sh.valid_to >= bars.dt_ny)
      ORDER BY sh.valid_from DESC LIMIT 1), i.ticker_canonical) AS symbol,
    i.asset_type, i.exchange, i.listed_at, i.delisted_at,
    bars.dt_ny, bars.ts_utc AS ts, bars.close_u AS close_unadjusted, curr.dollar_volume_20,
    {FEATURE_SNAPSHOT_PROJECTION_SQL},
    json_build_object('open',CASE WHEN bars.open_fa IS NULL THEN 'unadjusted' ELSE 'forward_adjusted' END,
      'high',CASE WHEN bars.high_fa IS NULL THEN 'unadjusted' ELSE 'forward_adjusted' END,
      'low',CASE WHEN bars.low_fa IS NULL THEN 'unadjusted' ELSE 'forward_adjusted' END,
      'close',CASE WHEN bars.close_fa IS NULL THEN 'unadjusted' ELSE 'forward_adjusted' END) AS price_source
    FROM eod_bars bars JOIN instruments i ON i.id=bars.instrument_id
    LEFT JOIN daily_features curr ON curr.instrument_id=bars.instrument_id AND curr.dt_ny=bars.dt_ny
    LEFT JOIN LATERAL (SELECT * FROM daily_features f WHERE f.instrument_id=bars.instrument_id
      AND f.dt_ny < bars.dt_ny AND (i.listed_at IS NULL OR f.dt_ny >= i.listed_at)
      ORDER BY f.dt_ny DESC LIMIT 1) prev ON TRUE
    WHERE bars.instrument_id IN :ids AND bars.dt_ny <= :session
      AND (i.listed_at IS NULL OR bars.dt_ny >= i.listed_at) ORDER BY bars.dt_ny,i.id"""


def load_history(db: Session, ids: list[int], session: date) -> dict[int, list[dict]]:
    groups = {i: [] for i in ids}
    for row in db.execute(text(HISTORY_SQL).bindparams(bindparam("ids", expanding=True)),
                          {"ids":ids, "session":session}).mappings():
        groups[row["instrument_id"]].append(dict(row))
    return groups


def coverage_reason(rows: list[dict], session: date, runtime: dict) -> str | None:
    if not rows or rows[-1]["dt_ny"] != session:
        return "missing_session"
    required = required_feature_keys(runtime["strategy_type"], runtime["params"])
    needed = quant_kernel.observation_history_length(runtime)
    if len(rows) < needed:
        return "insufficient_history"
    if any(rows[-1].get(k) is None for k in required):
        return "missing_required_field"
    for row in rows:
        if any(not math.isfinite(float(row[k])) for k in required if row.get(k) is not None):
            return "invalid_data"
        if any(row.get(k) is None for k in ("open","high","low","close")):
            return "missing_ohlc"
        if any(not math.isfinite(float(row[k])) for k in ("open","high","low","close")):
            return "invalid_data"
        if min(row[k] for k in ("open","high","low","close")) <= 0 or row["high"] < max(row["open"],row["close"],row["low"]) or row["low"] > min(row["open"],row["close"],row["high"]):
            return "invalid_data"
    if any(rows[-1].get(k) is None for k in required):
        return "missing_required_field"
    return None


# Only publish market evidence, never execution plans or outcome-study payloads.
PRIVATE_EVIDENCE = {"position", "avg_entry_price", "position_holding_days", "stage_target_pct",
    "stop_price", "target_price", "invalidation_price", "entry_channel", "next_session_phase_geometry",
    "outcomes", "pending_outcomes", "execution", "config", "score_evidence"}

def market_evidence(value):
    if isinstance(value, dict):
        return {k:market_evidence(v) for k,v in value.items() if k not in PRIVATE_EVIDENCE}
    if isinstance(value, list):
        return [market_evidence(v) for v in value]
    return json_value(value)


def evaluate_instrument(rows: list[dict], runtime: dict, dataset=None, market_context=None) -> dict:
    runtime = json.loads(json.dumps(runtime))
    runtime["params"]["universe"] = {"symbols":[rows[-1]["symbol"]], "selection_mode":"explicit"}
    dataset = dataset if dataset is not None else build_in_memory_prepared_dataset(rows)
    dataset.sidecar["market_context"] = market_context or {}
    return dict(quant_kernel.observe_market(dataset, runtime))


class ScanInputUnavailable(ValueError):
    """A frozen scan cannot be retried against a different input generation."""


def validate_scan_inputs(db: Session, scan: SignalScanRun) -> None:
    version = scan.manifest["data_version"]
    if version is not None or scan.plan_id is not None:
        ready = db.get(SignalDataReady, (scan.market, scan.session_date))
        if ready is None or not ready.valid or version is None or ready.version != version:
            raise ScanInputUnavailable("market_data_changed: create a new scan after market data is ready")
    if scan.plan_id is not None:
        try:
            closed_market_session(db, scan.market, scan.session_date)
        except ValueError as exc:
            raise ScanInputUnavailable(str(exc)) from exc


def execute_scan(db: Session, scan: SignalScanRun, read_db: Session, heartbeat=lambda progress:None) -> None:
    acquire_market_data_read_lock(read_db, allow_draining=True)
    validate_scan_inputs(read_db, scan)
    market_session=read_db.get(SignalMarketSession,(scan.market,scan.session_date))
    confirmed_at=market_session.closes_at if market_session else None
    ranges={}
    children = list(db.scalars(select(SignalScanStrategyRun).where(SignalScanStrategyRun.scan_id == scan.id)))
    # Retry the same frozen membership and parameters; published observations use stable identities.
    unfinished = [c for c in children if c.status != "completed"]
    for child in unfinished:
        normalize_strategy_params(child.strategy_type, child.runtime["params"])
        if child.runtime["strategy_type"] != child.strategy_type:
            raise ValueError("scan runtime strategy type does not match its task")
        if child.algorithm_revision!=str(CATALOG[child.strategy_type]["algorithm_revision"]):
            child.status="failed";child.error="algorithm_revision_changed: create a new scan with the installed strategy revision"
    counters = {c.id:Counter() for c in unfinished}
    collected = {c.id:[] for c in unfinished}
    assets = dict(scan.assets or {})
    identities = [m["instrument_id"] for m in scan.manifest["members"]]
    contexts = {}
    for child in unfinished:
        risk = child.runtime["params"]["risk"]
        if child.strategy_type == "support_resistance" and risk["market_filter_enabled"]:
            symbol = risk["market_filter_symbol"]
            if symbol not in contexts:
                identity = read_db.scalar(select(Instrument.id).where(Instrument.ticker_canonical == symbol))
                history = load_history(read_db,[identity],scan.session_date)[identity] if identity else []
                contexts[symbol] = {str(r["dt_ny"].toordinal()):[float(r["close"]),float(r["sma_200"])] for r in history
                    if r.get("close") and r.get("sma_200")}
    for offset in range(0,len(identities),32):
        histories = load_history(read_db, identities[offset:offset+32], scan.session_date)
        for identity,rows in histories.items():
            ranges[str(identity)]={"from":str(rows[0]["dt_ny"]) if rows else None,"to":str(rows[-1]["dt_ny"]) if rows else None,"sessions":len(rows)}
            dataset = build_in_memory_prepared_dataset(rows) if rows else None
            for child in unfinished:
                if child.status == "failed":
                    continue
                reason = coverage_reason(rows,scan.session_date,child.runtime)
                risk = child.runtime["params"]["risk"]
                context = contexts.get(risk.get("market_filter_symbol"),{})
                if child.strategy_type == "support_resistance" and risk["market_filter_enabled"] and str(scan.session_date.toordinal()) not in context:
                    reason = "missing_market_filter_data"
                if reason:
                    counters[child.id][reason] += 1
                    continue
                try:
                    output = evaluate_instrument(rows,child.runtime,dataset,{"market":context})
                except (ValueError,RuntimeError,TypeError) as exc:
                    child.status="failed"; child.error=str(exc)[:2000]
                    counters[child.id]["calculation_error"] += 1
                    continue
                counters[child.id]["evaluated"] += 1
                events = list(output["observations"])
                if not events:
                    continue
                bars = [json_value(r) for r in [{**r,"session_index":i} for i,r in enumerate(rows)][-CHART_SESSIONS:]]
                asset = put_json({"schema_version":1,"instrument_id":identity,"bars":bars})
                assets[str(identity)] = asset
                for index,event in enumerate(events):
                    evidence = market_evidence(event["metadata"])
                    symbol = str(event["symbol"])
                    audit = market_evidence(output.get("audit",{}).get(symbol,{}))
                    # The audit is frozen before later sessions are loaded.
                    evidence.update(schema_version=1, reason=event["reason"], audit=audit,
                                    observations=market_evidence({k:rows[-1].get(k) for k in set(required_feature_keys(child.strategy_type,child.runtime["params"])) | {"open","high","low","close","volume","atr_14"}}), parameters=child.runtime["params"]["signal"])
                    strength = evidence.get("strength")
                    key = digest([identity,scan.session_date.isoformat(),event["event_type"], evidence.get("setup",{}).get("setup_id"),index])
                    collected[child.id].append(SignalObservation(
                        id=uuid5(NAMESPACE_URL,f"{child.id}:{key}"),scan_id=scan.id,strategy_run_id=child.id,
                        instrument_id=identity,symbol_as_of=symbol,session_date=scan.session_date,
                        confirmed_at=confirmed_at,event_type=event["event_type"],event_kind=event["event_kind"],
                        direction=event.get("direction"),event_key=key,passes_signal_filters=True if strength is None else bool(strength["passes_threshold"]),
                        strength=strength,evidence=evidence,snapshot_ref=asset))
            heartbeat({str(c.id):dict(expected=len(identities),evaluated=counters[c.id]["evaluated"],
                not_evaluated=sum(v for k,v in counters[c.id].items() if k!="evaluated"),
                reasons={k:v for k,v in counters[c.id].items() if k!="evaluated"}) for c in unfinished})
    for child in unfinished:
        count=counters[child.id]; evaluated=count.pop("evaluated",0)
        expected=len(identities)
        if child.status=="failed":
            count["strategy_failed"] += expected-evaluated-sum(count.values())
        else:
            child.status="completed" if evaluated==expected else "partial" if evaluated else "failed"
        child.coverage=dict(expected=expected,evaluated=evaluated,not_evaluated=expected-evaluated,reasons=dict(count))
        observations=collected[child.id]
        ranked=sorted([o for o in observations if o.strength],key=lambda o:(-o.strength["score"],o.instrument_id,o.event_key))
        for rank,o in enumerate(ranked,1):
            o.strategy_rank=rank; o.strength={**o.strength,"rank":rank}
        for observation in observations:
            db.merge(observation)
    completed=sum(c.status=="completed" for c in children)
    scan.status="completed" if completed==len(children) else "partial" if any(c.coverage["evaluated"] for c in children) else "failed"
    scan.coverage={str(c.id):c.coverage for c in children}
    scan.assets=assets
    scan.manifest={**scan.manifest,"input_ranges":ranges,"confirmation_precision":"timestamp" if confirmed_at else "session"}
    scan.finished_at=datetime.now(timezone.utc)
    scan.lease_expires_at=None
