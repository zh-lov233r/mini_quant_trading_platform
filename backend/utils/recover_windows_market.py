"""Local US recovery. Run as a module from the Windows application root."""
import argparse
import csv
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import psycopg
from backend.utils import backfill_adjusted_prices as adj, resolve_corporate_actions as review
from backend.utils import run_daily_market_backfill as daily, signal_market_state as state
from src.services import corporate_action_service as actions


def preview(url, manifest):
    with psycopg.connect(state.dsn(url)) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        check_identity(db)
        prepared = review.prepare_manifest(db, manifest)
        reviews = manifest['resolutions']
        with db.cursor(row_factory=review.dict_row) as cur:
            cur.execute("SELECT * FROM corporate_action_resolutions")
            previous = cur.fetchall()
        all_reviews = previous + reviews
        context = actions.load_applicability_context(db, all_reviews)
        groups = review.read_groups(db)
        report = actions.analyze_corporate_actions([x for g in groups.values() for x in g], all_reviews, applicability_context=context)
        if report["issues"]:
            raise actions.CorporateActionResolutionError(report["issues"])
        events = {}
        for a in report["actions"]:
            events.setdefault(a["instrument_id"], []).append(adj.ActionRow(a["ex_date"],a["action_type"],
                adj._to_float_or_none(a["split_from"]),adj._to_float_or_none(a["split_to"]),adj._to_float_or_none(a["cash_amount"])))
        names = dict(db.execute("SELECT id,ticker_canonical FROM instruments"))
        stale = {i:(start,n) for i,start,n in db.execute("""SELECT b.instrument_id,min(b.dt_ny),
            count(*) filter (where f.instrument_id is null) FROM eod_bars b JOIN instruments i ON i.id=b.instrument_id
            LEFT JOIN daily_features f USING(instrument_id,dt_ny)
            WHERE i.currency='USD' AND (f.instrument_id IS NULL OR f.asof<b.asof) GROUP BY b.instrument_id""")}
        result = []
        for index,i in enumerate(adj._load_action_instruments(db),1):
            bars = adj._fetch_bars(db,i)
            stored = {r[0]: r[1:] for r in db.execute(adj.STORED_ADJUSTMENTS_SQL, {"instrument_id":i})}
            delta = adj.changed_adjustment_rows(adj._compute_adjusted_rows(i,bars,events.get(i,[])), stored)
            if index % 500 == 0:
                print("Checked",index,flush=True)
            if not delta and i not in stale:
                continue
            start,missing = stale.get(i,(date.max,0))
            if delta:
                start = min(start,delta[0][1])
            n = sum(day>=start for day in stored)
            result.append(dict(instrument_id=i,ticker=names[i],first_feature=start,last_feature=max(stored),
                first_price=delta[0][1] if delta else None,last_price=delta[-1][1] if delta else None,
                price_updates=len(delta),feature_inserts=missing,feature_updates=n-missing,
                delta_digest=sha256(actions.canonical_json(delta).encode()).hexdigest()))
        print("Inserts",len({r["source_fingerprint"] for r,_ in prepared}-{r["source_fingerprint"] for r in previous}))
        print("Affected",len(result),*[sum(r[k] for r in result) for k in ("price_updates","feature_inserts","feature_updates")])
        return result


def check_identity(db):
    if review.target(db) != dict(database="hzy", schema="public", address="127.0.0.1/32", port=5433) or db.info.user != "quant":
        raise ValueError("Wrong Windows database")


def verify_target(url):
    with psycopg.connect(state.dsn(url), options="-c default_transaction_read_only=on") as db:
        check_identity(db)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    folder = args.folder.resolve()
    manifest_path = folder / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    impact = folder / "impact.csv"
    url = os.environ["DATABASE_URL"]
    verify_target(url)
    if not args.apply:
        rows = preview(url, manifest)
        if rows:
            with impact.open("x",newline="") as out:
                writer = csv.DictWriter(out,fieldnames=rows[0])
                writer.writeheader()
                writer.writerows(rows)
        return
    with impact.open(newline="") as f:
        expected = list(csv.DictReader(f))
    if not expected or args.start > args.end or not (folder / "market.dump").is_file():
        raise ValueError("Review the preview, dates and backup before applying")
    owner = daily.MaintenanceWindow(url,market="US")
    try:
        owner.start()
        rows = preview(url, manifest)
        if [{k:str(v) if v is not None else "" for k,v in row.items()} for row in rows] != expected:
            raise ValueError("Impact changed. Preview again")
        if json.loads(manifest_path.read_text()) != manifest:
            raise ValueError("Review manifest changed")
        daily._run_step("apply-reviews", Path(review.__file__), [
            "--apply","--manifest",str(manifest_path),"--expected-database","hzy",
            "--backup",str(folder / "resolution-snapshot.json")],database_url=url)
        daily._run_adjusted_price_refresh([],database_url=url)
        daily._run_step("repair-features", Path(__file__).with_name("backfill_daily_features.py"),
                        ["--market","US","--repair-stale"],database_url=url)
        report = daily._run_quality_check(url,args.end,strict=False,market="US")
        owner.quality_report = report
        state.publish_ready(url,"US",args.start,args.end)
        state.require_sessions(url,"US",args.start,args.end,published=True)
        owner.succeed(quality_report=report)
        print("Offline recovery completed")
    except daily.MarketDataQualityError as error:
        owner.quality_report = error.report
        raise
    finally:
        owner.fail_if_open()


if __name__ == "__main__":
    os.environ.update(PAPER_TRADING_SCHEDULER_ENABLED="false",PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS="false")
    main()
