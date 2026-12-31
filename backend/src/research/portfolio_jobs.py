"""Durable portfolio jobs processed under the research worker ownership lock."""
from __future__ import annotations

import asyncio
import gzip
from hashlib import sha256
import json
import logging
import time
from datetime import date

from sqlalchemy import inspect, select, update
from sqlalchemy.exc import IntegrityError

from src.core.db import SessionLocal
from src.models.tables import ResearchPortfolioRun as Run
from src.research import portfolio_inputs as inputs, portfolio_search
from src.research.portfolio_schemas import PortfolioPlan
from src.research.service import ResearchError
from src.services.native_replay import _put, _verified, _json
from src.services.portfolio_engine import Replay, reference_values, targets
from src.services.portfolio_metrics import member_risk, portfolio_summary
from src.services.research_read_service import sealed_windows, window_sealed

FIELDS = {
    "signals":"day member instrument buy eligible score size stage reason metadata rule",
    "positions":"day member instrument symbol quantity mark average stage",
    "allocations":"day member target invested requested assigned used cash transfers contribution fees slippage",
    "rejections":"day member instrument reason amount",
}


def ready(db):
    if not inspect(db.connection()).has_table(Run.__tablename__):
        raise ResearchError("portfolio_schema_missing","Install the portfolio table from research_topics.sql",503)


def item(row):
    return dict(id=row.id,name=row.spec["name"],status=row.status,progress=row.progress,
                source_id=row.source_id,created_at=row.created_at,updated_at=row.updated_at,
                error_code=row.error_code,error_detail=row.error_detail,persist=row.spec["persist"],
                fee_policy=row.spec["fee_policy"],commission_bps=row.spec["commission_bps"],
                minimum=row.spec["minimum"],slippage_bps=row.spec["slippage_bps"])


def lookup(db, run_id, lock=False):
    ready(db)
    row = db.get(Run,str(run_id),with_for_update=lock)
    if row is None:
        raise ResearchError("portfolio_not_found","Portfolio run not found",404)
    inputs.guard(db,PortfolioPlan.model_validate(row.spec))
    return row


def list_runs(db,limit,offset):
    ready(db)
    seals = sealed_windows(db)
    found = []
    for row in db.scalars(select(Run).order_by(Run.created_at.desc(),Run.id.desc()).execution_options(yield_per=50)):
        if not window_sealed(seals, inputs.guard_start(date.fromisoformat(row.spec["start"])), row.spec["end"]):
            found.append(item(row))
        if len(found) >= offset + limit:
            break
    return found[offset:]


def detail(db,run_id):
    row=lookup(db,run_id)
    snapshot=row.snapshot
    if row.source_id and "members" in snapshot:
        plan=PortfolioPlan.model_validate(row.spec)
        members={m["key"]:m for m in [*snapshot["members"],*snapshot.get("alternatives",[])]}
        if snapshot.get("rolling_replay") and row.result and "summary" in row.result:
            weights=row.result["summary"]["initial_weights"]
            snapshot=dict(snapshot,members=[dict(m,weight=w,budget=w*plan.capital) for m,w in
                                           zip(members.values(),weights,strict=True)])
        else:
            snapshot=dict(snapshot,members=[dict(members[m.key],weight=w,budget=w*plan.capital)
                                            for m,w in zip(plan.members,plan.policy().weights,strict=True)])
    return dict(**item(row),spec=row.spec,snapshot=snapshot,inputs=row.inputs,
                summary=row.result.get("summary") if row.result else None)


def enqueue(db,plan,review,key,source_id=None,rolling=None):
    ready(db)
    inputs.guard(db,plan)
    spec=plan.model_dump(mode="json")
    def existing():
        old=db.scalar(select(Run).where(Run.request_key==key))
        if old and (old.spec!=spec or old.snapshot["review"]!=review or old.source_id!=source_id
                    or old.snapshot.get("rolling_replay")!=rolling):
            raise ResearchError("idempotency_conflict","Request key belongs to another portfolio")
        return old
    prior=existing()
    if prior:
        return item(prior)
    source=lookup(db,source_id) if source_id else None
    snapshot=source.snapshot if source else inputs.review(db,plan)
    if review!=snapshot["review"]:
        raise ResearchError("portfolio_review_changed","Review the updated members or universe before running")
    if rolling:
        snapshot=dict(snapshot,rolling_replay=rolling)
    row=Run(request_key=key,spec=spec,snapshot=snapshot,source_id=source_id,inputs=source.inputs if source else None)
    if plan.search and source and source.result and "candidates" in source.result:
        row.result = {key: source.result[key] for key in ("candidates", "trained_folds") if key in source.result}
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        prior=existing()
        if not prior:
            raise
        return item(prior)
    return item(row)


def replay(db,run_id,key,candidate=None,rolling=False):
    source=lookup(db,run_id)
    if source.status not in ("failed","completed","cancelled"):
        raise ResearchError("portfolio_in_progress","Wait for the current run to stop")
    plan=PortfolioPlan.model_validate(source.spec)
    frozen=source.snapshot.get("rolling_replay")
    if rolling:
        validation=(source.result or {}).get("summary",{}).get("rolling")
        if candidate is not None or source.status!="completed" or not plan.search or not validation:
            raise ResearchError("portfolio_rolling_unavailable","Select a completed walk-forward result",409)
        frozen={"decisions":validation["decisions"],"path":validation["path"]}
        plan.search=False
        plan.persist="full"
        for member in plan.members:
            member.parameter_options=[]
    elif candidate is not None:
        entries=(source.result or {}).get("candidates",[])
        if source.status!="completed" or not plan.search or not 0<=candidate<len(entries):
            raise ResearchError("candidate_not_found","Unknown completed portfolio candidate",404)
        c=entries[candidate]
        if not c.get("path"):
            raise ResearchError("portfolio_candidate_incomplete","This candidate has no verified account path",409)
        plan=portfolio_search.candidate_plan(plan,c["keys"],c["cash"],c["weighting"],source.snapshot.get("alternatives",[]),c.get("tilt"))
        plan.persist="full"
    elif source.status=="completed":
        if plan.search:
            raise ResearchError("select_candidate","Select a search candidate to replay")
        plan.persist="full"
    return enqueue(db,plan,source.snapshot["review"],key,source.id,frozen)


def cancel(db,run_id):
    row=lookup(db,run_id,True)
    if row.status in ("queued","running"):
        row.status="cancelled"
        db.flush()
    return item(row)


def records(db,run_id,section,offset,limit,day,member,instrument):
    row=lookup(db,run_id)
    if not row.result or "pages" not in row.result:
        raise ResearchError("portfolio_not_completed","Portfolio results are unavailable")
    pages=row.result["pages"].get(section)
    if pages is None:
        raise ResearchError("portfolio_not_saved","Replay with full detail to inspect this section",404)
    found=[]
    total=0
    root=inputs.storage()
    for page in pages:
        if day and not page["first"]<=day.toordinal()<=page["last"]:
            continue
        try:
            data=json.loads(gzip.decompress(_verified(root,page["digest"]).read_bytes()))
        except (ValueError,OSError,EOFError) as exc:
            raise ResearchError("portfolio_archive_missing","Saved portfolio page is missing or damaged",409) from exc
        for event in data:
            if ((day and event["day"]!=day.toordinal()) or (member and event.get("member")!=member)
                    or (instrument and event.get("instrument")!=instrument)):
                continue
            if offset<=total<offset+limit:
                event["date"]=date.fromordinal(event["day"]).isoformat()
                found.append(event)
            total+=1
    return dict(total=total,offset=offset,limit=limit,items=found)


def materialize(tr,progress,*,save_pages=True):
    root=inputs.storage()
    summary=portfolio_summary(tr)
    if save_pages:
        summary["risk_attribution"] = member_risk(tr)
    pages={}
    checksums=[]
    sections=["daily"]+(["fills",*FIELDS] if tr.detail else [])
    for section in sections:
        events=getattr(tr,section)
        pages[section]=[]
        for start in range(0,len(events),512):
            data=events[start:start+512]
            if section in FIELDS:
                keys=FIELDS[section].split()
                data=[dict(zip(keys,event,strict=True)) for event in data]
            if section=="daily":
                data = [dict(event, fills_hash=tr.fill_hashes[start+j]) for j,event in enumerate(data)]
                for event in data:
                    event["checksum"]=sha256(_json(event)).hexdigest()
                    checksums.append(event["checksum"])
            if save_pages:
                digest=_put(root,gzip.compress(_json(data),compresslevel=3,mtime=0))
                pages[section].append(dict(first=data[0]["day"],last=data[-1]["day"],digest=digest))
            if start%8192==0:
                progress(95)
    summary.update(rows={s:len(getattr(tr,s)) for s in sections},
                   path=sha256(_json(checksums)).hexdigest())
    return dict(summary=summary,pages=pages)


def compute(market,plan,progress,*,save_pages=True):
    p=plan.policy()
    reference=None
    if p.weighting in ("inverse","combined","risk_budget"):
        reference=reference_values(market,p,lambda i,n:progress(60+int(12*i/n)))
    schedule=targets(market,p,reference)
    tr=Replay(market,p,schedule,plan.persist=="full")
    tr.run(checkpoint=lambda i,n:progress(72+int(22*i/n)))
    return materialize(tr,progress,save_pages=save_pages)


def process_next(factory=SessionLocal,stopping=lambda:False):
    with factory() as db:
        row=db.scalar(select(Run).where(Run.status=="queued").order_by(Run.created_at,Run.id)
                      .with_for_update(skip_locked=True).limit(1))
        if row is None:
            return False
        row.status="running"
        run_id,spec,snapshot,digest,source_id=row.id,row.spec,row.snapshot,row.inputs,row.source_id
        db.commit()

    last_check=0.
    last_percent=-1
    def progress(percent,**fields):
        nonlocal last_check,last_percent
        if stopping():
            raise ResearchError("worker_stopped","Worker interrupted, retry the saved run")
        now=time.monotonic()
        if not fields and percent==last_percent and now-last_check < 2.:
            return
        last_percent,last_check=percent,now
        with factory() as db:
            changed=db.execute(update(Run).where(Run.id==run_id,Run.status=="running")
                               .values(progress=percent,**fields)).rowcount
            if not changed:
                raise ResearchError("portfolio_cancelled","Portfolio cancelled")
            db.commit()

    try:
        plan=PortfolioPlan.model_validate(spec)
        with factory() as db:
            inputs.guard(db,plan)
            if not digest:
                digest=inputs.freeze(db,plan,snapshot,progress)
                progress(34,inputs=digest)
        market=inputs.restore(digest,snapshot,progress)
        if plan.search:
            with factory() as db:
                parent=db.get(Run,source_id) if source_id else None
                saved=(parent.result or {}) if parent else {}
            def evaluate(subset,candidate,check):
                return compute(subset,candidate,check,save_pages=False)
            alternatives=snapshot.get("alternatives",[])
            candidates=portfolio_search.search(market,plan,evaluate,progress,saved.get("candidates",[]),alternatives)
            if candidates[0].get("error"):
                result=dict(summary=dict(metrics={},spy={},counts={},members=[],years={},regimes={},rows={},
                                         path=None,baseline_error=candidates[0]["error"]),pages={})
            else:
                result=compute(portfolio_search.candidate_market(market,plan),plan,lambda _:progress(99))
            result["candidates"]=candidates
            result["summary"]["candidates"]=candidates
            def save_fold(decisions):
                progress(99, result={"candidates": candidates, "trained_folds": decisions})
            rolling=portfolio_search.rolling_selection(market,plan,lambda i,n: progress(99),alternatives,
                saved.get("trained_folds",[]),save_fold)
            if rolling:
                account,decisions=rolling
                held_out=materialize(account,lambda _:progress(99),save_pages=False)["summary"]
                result["summary"]["rolling"]=dict(decisions=decisions,exit_policy=account.policy.year,
                    **{k:held_out[k] for k in ("metrics","years","regimes","path")})
                result["trained_folds"]=decisions
        elif snapshot.get("rolling_replay"):
            frozen=snapshot["rolling_replay"]
            rolling=portfolio_search.rolling_selection(market,plan,lambda i,n:progress(90),
                snapshot.get("alternatives",[]),saved=frozen["decisions"])
            account,decisions=rolling
            if decisions!=frozen["decisions"]:
                raise ValueError("walk-forward decisions differ from the frozen selection")
            result=materialize(account,progress)
            result["summary"]["initial_weights"]=list(account.daily[0]["weights"])
            result["summary"]["matched_source"]=result["summary"]["path"]==frozen["path"]
        else:
            selected=portfolio_search.candidate_market(market,plan) if source_id else market
            result=compute(selected,plan,progress)
        with factory() as db:
            inputs.guard(db,plan)
            if source_id and not snapshot.get("rolling_replay"):
                previous=db.get(Run,source_id)
                if previous.result and previous.result.get("summary") and not plan.search:
                    prior=previous.result["summary"]["path"]
                    if previous.spec.get("search"):
                        matches=[c for c in previous.result["candidates"] if c["keys"]==[m.key for m in plan.members]
                                 and c["cash"]==plan.cash_fraction and c["weighting"]==plan.weighting
                                 and c["weights"]==list(plan.policy().weights)]
                        if len(matches)!=1:
                            raise ValueError("candidate configuration differs from frozen search")
                        prior=matches[0]["path"]
                    result["summary"]["matched_source"]=prior==result["summary"]["path"]
                    if not result["summary"]["matched_source"] and not previous.spec.get("search"):
                        result["summary"]["first_difference"]=first_difference(previous.result,result)
        progress(100,status="completed",result=result)
    except Exception as exc:
        # This is the worker boundary. Never return connection errors or SQL to the browser.
        if isinstance(exc,ResearchError) and exc.code=="portfolio_cancelled":
            return True
        logging.exception("Portfolio replay failed for %s",run_id)
        message=str(exc)[:500] if isinstance(exc,(ValueError,ArithmeticError)) else "Portfolio execution failed"
        with factory() as db:
            db.execute(update(Run).where(Run.id==run_id,Run.status=="running")
                       .values(status="failed",error_code=getattr(exc,"code",None) or "portfolio_failed",
                               error_detail=message))
            db.commit()
    return True


def first_difference(old,new):
    from itertools import zip_longest
    def days(result):
        for page in result["pages"]["daily"]:
            yield from json.loads(gzip.decompress(_verified(inputs.storage(),page["digest"]).read_bytes()))
    for a,b in zip_longest(days(old),days(new)):
        if a!=b:
            return date.fromordinal((a or b)["day"]).isoformat()
    return None


async def run(stop):
    with SessionLocal() as db:
        if not inspect(db.get_bind()).has_table(Run.__tablename__):
            logging.warning("Portfolio queue disabled until research_portfolio_runs is installed")
            return
        db.execute(update(Run).where(Run.status=="running").values(status="failed",
            error_code="worker_interrupted",error_detail="Research worker restarted, retry from frozen inputs"))
        db.commit()
    while not stop.is_set():
        if not await asyncio.to_thread(process_next,SessionLocal,stop.is_set):
            try:
                await asyncio.wait_for(stop.wait(),timeout=2)
            except TimeoutError:
                continue
