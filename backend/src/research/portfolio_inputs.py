"""Freeze members at approval and content-addressed, read-locked inputs at execution."""
from __future__ import annotations

from datetime import date, timedelta
from hashlib import sha256
import json
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import quant_kernel
from sqlalchemy import text

from src.models.tables import Strategy
from src.research import service as research
from src.research.portfolio_schemas import PortfolioPlan
from src.research.portfolio_search import upper_bound
from src.services.adaptive_research_service import _normalize_candidate
from src.services.backtest_benchmark_service import load_benchmark_input
from src.services.backtest_engine import _load_prepared_dataset
from src.services.backtest_universe_service import ResolvedInstrument, ResolvedUniverse, resolve_backtest_universe
from src.services.columnar_market_data_loader import close_market_dataset
from src.services.market_data_maintenance_service import acquire_market_data_read_lock
from src.services.native_replay import NativeArchive, _json, _put, _verified, archive_root
from src.services.portfolio_market import Market
from src.services.strategy_registry import require_strategy_algorithm, strategy_data_requirements
from src.services.strategy_research_presets import PRESETS, preset_overrides
from src.services.execution_profile_service import bind_profile_calendar, load_profile_market, profile_regime, require_profile_us_instruments
from src.services.support_resistance_risk_service import load_support_risk_context


def _engine_digest():
    src = Path(__file__).resolve().parents[1]
    files = [src/"services"/"merger_settlement_service.py", src/"services"/"strategy_research_presets.py",
             src/"services"/"execution_profile_service.py",
             *sorted((src/"services").glob("portfolio_*.py")),
             *sorted((src/"research").glob("portfolio_*.py"))]
    return research.canonical_hash({file.name: sha256(file.read_bytes()).hexdigest() for file in files})


ENGINE_DIGEST = _engine_digest()


def storage():
    root = archive_root().parent / "portfolio-replays"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def guard_start(start):
    return min(start-timedelta(days=400), date(start.year-1,12,1))


def guard(db, plan):
    # Check the complete warm-up, including the previous year-end selection.
    research.guard_window(db, guard_start(plan.start), plan.end)


def identity_exclusions(db, plan, fixed_ids=None):
    # In affected archives, Barrick's GOLD bars were assigned to the later
    # issuer's share class. Do not carry inventory or indicators across issuers.
    first = max(guard_start(plan.start), date(2019, 1, 2))
    last = min(plan.end, date(2025, 5, 8))
    if first > last:
        return []
    rows = db.execute(text("""
        SELECT i.id, i.share_class_figi FROM instruments i
        WHERE i.share_class_figi='BBG005ZVDK57' AND EXISTS (
            SELECT 1 FROM symbol_history h WHERE h.instrument_id=i.id
              AND h.is_primary AND h.symbol='GOLD'
              AND h.valid_from<=:last AND (h.valid_to IS NULL OR h.valid_to>=:first)
        )
    """), dict(first=first, last=last)).all()
    if fixed_ids is not None:
        if any(row.id in fixed_ids for row in rows):
            raise ValueError("Conflicting historical GOLD issuers in the portfolio or warm-up window")
        return []
    return [row.share_class_figi for row in rows]


def annual_universe(db, year, top, excluded):
    rows = db.execute(text("""
        WITH cutoff AS (
            SELECT f.dt_ny AS day FROM daily_features f JOIN instruments i ON i.id=f.instrument_id
            WHERE f.dt_ny < :first AND f.dt_ny >= :earliest AND i.asset_type='CS'
              AND i.exchange IN ('XNAS','XNYS','XASE')
            ORDER BY f.dt_ny DESC LIMIT 1
        )
        SELECT i.id, i.ticker_canonical, i.listed_at, i.delisted_at, c.day
        FROM cutoff c JOIN daily_features f ON f.dt_ny=c.day
        JOIN eod_bars b ON b.dt_ny=f.dt_ny AND b.instrument_id=f.instrument_id
        JOIN instruments i ON i.id=f.instrument_id
        WHERE i.asset_type='CS' AND i.exchange IN ('XNAS','XNYS','XASE')
          AND NOT (i.share_class_figi=ANY(CAST(:excluded AS text[])))
          AND (i.listed_at IS NULL OR i.listed_at<=c.day)
          AND (i.delisted_at IS NULL OR i.delisted_at>c.day)
          AND b.close_u >= 5 AND f.dollar_volume_20 > 0
        ORDER BY f.dollar_volume_20 DESC, i.id LIMIT :top
    """), dict(first=date(year,1,1),earliest=date(year-1,12,1),top=top,excluded=excluded)).mappings().all()
    if len(rows) != top:
        raise ValueError(f"insufficient eligible names in the prior December for {year}")
    items = [ResolvedInstrument(r["id"],r["ticker_canonical"] or "",(),False,r["listed_at"],r["delisted_at"])
             for r in rows]
    return items,rows[0]["day"].isoformat()


def review(db, plan: PortfolioPlan):
    guard(db,plan)
    members = []
    seen = set()
    for item,weight in zip(plan.members,plan.policy().weights,strict=True):
        catalog = research.catalog_entry(item.strategy_type)
        strategy = research.get(db,Strategy,item.strategy_id) if item.strategy_id else None
        if strategy:
            require_strategy_algorithm(strategy)
            if strategy.strategy_type != item.strategy_type:
                raise ValueError("strategy type differs from the requested member")
        params = _normalize_candidate(db,strategy_type=item.strategy_type,
            base_params=strategy.params if strategy else catalog["defaults"],overrides=item.strategy_overrides,
            symbols=plan.symbols,basket_id=None)
        identity = research.canonical_hash([item.strategy_type,params["signal"],params["risk"],params["execution"]])
        if identity in seen:
            raise ValueError("duplicate normalized portfolio parameters")
        seen.add(identity)
        members.append(dict(key=item.key,name=item.name,strategy_type=item.strategy_type,
            params=params,params_hash=identity,algorithm_revision=catalog["algorithm_revision"],
            weight=weight,budget=plan.capital*weight,priority=item.priority))
    alternatives=[]
    ids={m["key"] for m in members}
    pairings = list(zip(plan.members, members, strict=True))
    options = [(item, base, option, None) for item, base in pairings for option in item.parameter_options]
    if plan.search:
        for item, base in pairings:
            for preset in PRESETS.get(item.strategy_type, []):
                options.append((item, base, preset_overrides(base["params"], preset), preset))
    for item, base, option, preset in options:
        params=_normalize_candidate(db,strategy_type=item.strategy_type,base_params=base["params"],
            overrides=option,symbols=plan.symbols,basket_id=None)
        identity=research.canonical_hash([item.strategy_type,params["signal"],params["risk"],params["execution"]])
        if identity in seen:
            if preset is not None:
                continue
            raise ValueError("parameter options must have distinct effective parameters")
        seen.add(identity)
        key="V"+research.canonical_hash([item.key,identity])[:20]
        if key in ids:
            raise ValueError("parameter option key conflicts with another member")
        ids.add(key)
        alternatives.append(dict(base,key=key,parent_key=item.key,overrides=option,params=params,params_hash=identity,
                                 research_preset=preset["key"] if preset else None,grade=preset["grade"] if preset else None))
    fixed = None
    if plan.universe == "symbols":
        fixed = resolve_backtest_universe(db, plan.symbols,start_date=plan.start,end_date=plan.end)
        missing = set(plan.symbols)-{k for item in fixed.instruments for k in item.requested_symbols}
        if missing:
            raise ValueError("unresolved symbols: "+", ".join(sorted(missing)))
    excluded = identity_exclusions(db, plan, fixed.instrument_ids if fixed else None)
    periods, known = [], set()
    rows=0
    for year in range(plan.start.year, plan.end.year+1):
        start=max(plan.start,date(year,1,1))
        end=min(plan.end,date(year,12,31))
        if fixed:
            instruments, cut = fixed.instruments, None
        else:
            instruments, cut = annual_universe(db, year, plan.top, excluded)
        ids = sorted(i.instrument_id for i in instruments)
        known.update(ids)
        coverage=ids if plan.year=="reset" else sorted(known)
        periods.append(dict(start=start.isoformat(),end=end.isoformat(),cut=cut,active=ids,coverage=coverage))
        rows += ((end-start).days+401)*len(coverage)
    # Includes one warm-up per period plus the active sessions, before weekends are removed.
    material_count=len(members)+len(alternatives)
    if rows * material_count > 120_000_000:
        raise ValueError("portfolio exceeds 120 million member calendar rows, reduce coverage")
    result=dict(members=members,alternatives=alternatives,periods=periods,excluded_figis=excluded,estimated_rows=rows*material_count,
                binary=quant_kernel.BINARY_SHA256, engine=ENGINE_DIGEST)
    if plan.search:
        folds = max(0, len(periods) - 3)
        result["estimated_replays"] = upper_bound(len(members), len(alternatives), folds)
    return dict(review=research.canonical_hash([plan.model_dump(mode="json"),result]),**result)


def verify_engine(snapshot):
    if snapshot["binary"]!=quant_kernel.BINARY_SHA256 or snapshot["engine"]!=ENGINE_DIGEST:
        raise ValueError("portfolio engine or native build changed since approval")


def freeze(db, plan, snapshot, progress):
    verify_engine(snapshot)
    guard(db,plan)
    acquire_market_data_read_lock(db)
    fixed_ids = snapshot["periods"][0]["active"] if plan.universe == "symbols" else None
    if identity_exclusions(db, plan, fixed_ids) != snapshot["excluded_figis"]:
        raise ValueError("portfolio identity exclusions changed since approval")
    archive=NativeArchive()
    archive.root=storage()
    series=[]
    needs_profile = any(profile_regime(m["params"]) for m in [*snapshot["members"], *snapshot.get("alternatives", [])])
    if needs_profile:
        require_profile_us_instruments(db, {asset for period in snapshot["periods"] for asset in period["coverage"]})
    prototype=max(snapshot["members"],key=lambda m:strategy_data_requirements(m["strategy_type"]).history_length)
    for j,period in enumerate(snapshot["periods"]):
        progress(2+int(30*j/len(snapshot["periods"])))
        first,last=date.fromisoformat(period["start"]),date.fromisoformat(period["end"])
        ids=period["coverage"]
        rows=db.execute(text("""
            SELECT id,ticker_canonical,listed_at,delisted_at FROM instruments WHERE id=ANY(:ids) ORDER BY id
        """),{"ids":ids}).mappings().all()
        resolved=ResolvedUniverse(tuple(ResolvedInstrument(r["id"],r["ticker_canonical"] or "",(),False,
            r["listed_at"],r["delisted_at"]) for r in rows),membership_semantics=plan.universe)
        if resolved.instrument_ids != ids:
            raise ValueError("approved instrument identity is unavailable")
        benchmark=load_benchmark_input(db,"SPY",first,last)
        symbols=[r.canonical_symbol for r in resolved.instruments]
        pipeline,manifest,_,_=_load_prepared_dataset(db,runtime=prototype,symbols=symbols,
            resolved_universe=resolved,start_date=first,end_date=last,universe_policy=None,
            supplied=None,performance={})
        archive.chunks=[]
        try:
            for chunk in pipeline:
                try:
                    archive.consume(chunk.dataset)
                finally:
                    close_market_dataset(chunk.dataset)
        finally:
            pipeline.close()
        support={m["key"]:load_support_risk_context(db,m["params"]["risk"],
            date.fromisoformat(manifest["date_range"][0]),last)
            for m in snapshot["members"] if m["strategy_type"]=="support_resistance"}
        record = dict(chunks=archive.chunks, benchmark=benchmark, context=support, manifest=manifest)
        if needs_profile:
            record["profile_market"] = load_profile_market(db, first, last)
        series.append(record)
    return _put(archive.root,_json(dict(review=snapshot["review"],periods=series)))


def restore(digest,snapshot,progress):
    root=storage()
    data=json.loads(_verified(root,digest).read_bytes())
    verify_engine(snapshot)
    if data["review"]!=snapshot["review"]:
        raise ValueError("portfolio snapshot does not match")
    market=Market()
    panels=[]
    for period,series in zip(snapshot["periods"],data["periods"],strict=True):
        chunks=[]
        for chunk in series["chunks"]:
            sidecar=json.loads(_verified(root,chunk["sidecar"]).read_bytes())
            arrays={}
            for key,dtype,width in (("integers","<i8",9),("floats","<f8",35)):
                part=chunk[key]
                path=_verified(root,part["digest"])
                shape=tuple(part["shape"])
                if len(shape)!=2 or shape[1]!=width or shape[0]<=0 or path.stat().st_size!=math.prod(shape)*8:
                    raise ValueError("invalid frozen portfolio dimensions")
                arrays[key]=np.memmap(path,dtype=dtype,shape=shape,order="F",mode="r")
            chunks.append(SimpleNamespace(sidecar=sidecar,**arrays))
        market.add_period(chunks,series["benchmark"]["closes"],period["active"])
        panels.append(chunks)
    material_members=[*snapshot["members"],*snapshot.get("alternatives",[])]
    for i,member in enumerate(material_members):
        progress(35+int(25*i/len(material_members)))
        material=panels
        if member["strategy_type"]=="support_resistance":
            material=[[SimpleNamespace(integers=c.integers,floats=c.floats,
                sidecar=c.sidecar|{"support_risk_context":series["context"][member["key"]]}) for c in chunks]
                for chunks,series in zip(panels,data["periods"],strict=True)]
        runtimes = [
            bind_profile_calendar(member, period.get("profile_market", {}), expected_days=(
                date.fromisoformat(day) for day, _ in period["benchmark"]["closes"]
            )) for period in data["periods"]
        ]
        market.add_member(member["key"],runtimes,material,member["priority"])
    return market
