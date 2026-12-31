"""Dry-run a dated US metadata repair or apply a reviewed plan through the maintenance window."""
import argparse
from collections import defaultdict
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
import sys

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]
from backend.utils.dated_identity import listing_date, review_events
from backend.utils.market_data_maintenance_guard import normalize_dsn, require_market_data_maintenance_owner
from backend.utils.run_daily_market_backfill import MaintenanceWindow
from backend.utils.check_market_data_quality import run_checks
from backend.utils.signal_market_state import publish_ready
from src.services.market_data_maintenance_service import validate_quality_report


def encode(value):
    return json.dumps(value, sort_keys=True, default=str, allow_nan=False)


def prepare(db, folder, cutoff):
    target = db.execute("SELECT current_database(),host(inet_server_addr()),inet_server_port()").fetchone()
    scope = json.loads((folder / "scope.json").read_text())
    ids = sorted(set(scope["ids"]))
    if not ids or any(type(i) is not int or i <= 0 for i in ids):
        raise ValueError("Invalid instrument IDs")
    calendar = [date.fromisoformat(v) for v in scope["sessions"]]
    if not calendar or sorted(set(calendar)) != calendar or calendar[-1] > cutoff:
        raise ValueError("Invalid session dates")
    sessions = dict(zip(calendar[1:], calendar))
    panel, evidence = {}, defaultdict(list)
    with (folder / "observations.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            key = row["symbol"], row["date"]
            if date.fromisoformat(row["date"]) > cutoff or key in panel:
                raise ValueError("Duplicate or out-of-window observation")
            panel[key] = row
            if row["share_class_figi"]:
                evidence[row["share_class_figi"]].append(row)
    with db.cursor(row_factory=dict_row) as cur:
        items = cur.execute("""SELECT id, ticker_canonical AS ticker, cik, share_class_figi, composite_figi,
             exchange, listed_at, delisted_at, (SELECT min(dt_ny) FROM eod_bars b
             WHERE b.instrument_id=i.id AND b.dt_ny<=%s) AS first_bar
             FROM instruments i WHERE id=ANY(%s) AND currency='USD' ORDER BY id""", (cutoff, ids)).fetchall()
        if len(items) != len(ids):
            raise ValueError("Scope differs from US inventory")
        history, events = defaultdict(list), defaultdict(list)
        for h in cur.execute("""SELECT id, instrument_id, symbol, exchange, valid_from, valid_to,
                valid_from_precision, source FROM symbol_history WHERE is_primary AND instrument_id=ANY(%s)
                ORDER BY instrument_id,valid_from""", (ids,)):
            history[h["instrument_id"]].append(h)
        for e in cur.execute("""SELECT id,instrument_id,ticker,exchange,event_date,share_class_figi,composite_figi,
                resolution_reason, before_intervals, after_intervals, applied_at, asof
                FROM security_ticker_events WHERE instrument_id=ANY(%s) AND resolution_status='unresolved'
                AND event_type='ticker_change' AND vendor_source='massive' AND event_date<=%s
                ORDER BY instrument_id,event_date,id""", (ids, cutoff)):
            events[e["instrument_id"]].append(e)
    changes, claimed = [], set()
    for item in items:
        i = item["id"]
        listed = listing_date(item, evidence[item["share_class_figi"]], item["first_bar"])
        decisions, edits = review_events(item, events[i], history[i], panel, sessions)
        for h in history[i]:
            change = edits.get(h["id"], {})
            if "symbol" not in change:
                continue
            key = h["exchange"], change["symbol"]
            if key in claimed or db.execute("""SELECT 1 FROM symbol_history WHERE exchange=%s AND symbol=%s
                    AND valid_from<=%s AND (valid_to IS NULL OR valid_to>=%s) LIMIT 1""",
                    (*key, change["end"], change["start"])).fetchone():
                decisions, edits = {}, {}
                break
            claimed.add(key)
        if listed or decisions:
            changes.append(dict(item=item, listed=listed, decisions=decisions, edits=edits,
                                before=history[i], events=[e for e in events[i] if e["id"] in decisions]))
    return dict(target=target, cutoff=cutoff, changes=changes, inputs=[
        hashlib.sha256((folder / file).read_bytes()).hexdigest() for file in ("scope.json", "observations.jsonl")])


def apply_changes(db, plan):
    for row in plan["changes"]:
        i = row["item"]["id"]
        if row["listed"]:
            if db.execute("""UPDATE instruments SET listed_at=%s,updated_at=now()
                    WHERE id=%s AND listed_at IS NULL""", (row["listed"], i)).rowcount != 1:
                raise ValueError("Listing changed during review")
        after = []
        for h in row["before"]:
            edit = row["edits"].get(h["id"])
            if not edit:
                after.append(h)
                continue
            parts = []
            if "symbol" in edit:
                start, end = edit["start"], edit["end"]
                if h["valid_from"] < start:
                    parts.append(dict(h, valid_to=start - timedelta(days=1)))
                parts.append(dict(h, valid_from=start, valid_to=end, symbol=edit["symbol"],
                                  source="reviewed_identity", valid_from_precision="exact"))
                if not h["valid_to"] or end < h["valid_to"]:
                    parts.append(dict(h, valid_from=end + timedelta(days=1),
                                      source="reviewed_identity", valid_from_precision="exact"))
            else:
                parts.append(dict(h, source="reviewed_identity", valid_from_precision="exact"))
            for n, part in enumerate(parts):
                if n == 0:
                    updated = db.execute("""UPDATE symbol_history SET valid_to=%(valid_to)s, symbol=%(symbol)s,
                        source=%(source)s,valid_from_precision=%(valid_from_precision)s,updated_at=now(),asof=now()
                        WHERE id=%(id)s AND instrument_id=%(instrument_id)s AND is_primary""", part)
                    if updated.rowcount != 1:
                        raise ValueError("Interval changed during review")
                else:
                    part["id"] = db.execute("""INSERT INTO symbol_history(instrument_id,exchange,mic,symbol,
                            currency,valid_from,valid_to,is_primary,valid_from_precision,source)
                        SELECT instrument_id,exchange,mic,%(symbol)s,currency,%(valid_from)s,%(valid_to)s,
                            TRUE,'exact','reviewed_identity' FROM symbol_history WHERE id=%(id)s RETURNING id""",
                        part).fetchone()[0]
                after.append(part)
        for e in row["events"]:
            status = row["decisions"][e["id"]]
            if status == "applied" and not any(h["symbol"] == e["ticker"] and h["exchange"] == e["exchange"]
                    and h["valid_from"] == e["event_date"] and h["valid_from_precision"] == "exact" for h in after):
                raise ValueError("Missing exact event interval")
            reason = "dated primary interval" if status == "applied" else "same ticker and venue already verified"
            if db.execute("""UPDATE security_ticker_events SET resolution_status=%s,resolution_reason=%s,
                    before_intervals=%s,after_intervals=%s,applied_at=CASE WHEN %s='applied' THEN now() END,
                    asof=now() WHERE id=%s AND resolution_status='unresolved'""",
                    (status, "reviewed_identity: " + reason, Jsonb(json.loads(encode(row["before"]))),
                     Jsonb(json.loads(encode(after))), status, e["id"])).rowcount != 1:
                raise ValueError("Event changed during review")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--cutoff", type=date.fromisoformat, required=True)
    parser.add_argument("--preview", type=Path, required=True)
    parser.add_argument("--apply", metavar="PLAN_SHA256")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    url = normalize_dsn(os.environ.get("DATABASE_URL") or os.environ["SQLALCHEMY_DATABASE_URL"])
    with psycopg.connect(url) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        plan = prepare(db, args.folder, args.cutoff)
        state = db.execute("SELECT status,validation_scope FROM market_data_maintenance_state WHERE id=1").fetchone()
        last = db.execute("SELECT max(session_date) FROM signal_data_ready WHERE market='US' AND valid").fetchone()[0]
    data = encode(plan).encode()
    digest = hashlib.sha256(data).hexdigest()
    print(plan["target"], len(plan["changes"]), digest, flush=True)
    if not args.apply:
        args.preview.write_bytes(data)
        return
    if args.apply != digest or args.preview.read_bytes() != data or not args.backup or state != ("ready", "full"):
        raise ValueError("Apply requires the verified preview, a backup and full market readiness")
    if not plan["changes"]:
        return
    window = MaintenanceWindow(url, market="US")
    try:
        with args.backup.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        window.start()
        os.environ["MARKET_DATA_MAINTENANCE_OWNER"] = str(window.owner_token)
        require_market_data_maintenance_owner(url)
        with psycopg.connect(url) as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
            db.execute("SET LOCAL lock_timeout='5s'")
            if encode(prepare(db, args.folder, args.cutoff)).encode() != data:
                raise ValueError("Plan changed under the maintenance lock")
            apply_changes(db, plan)
            quality = run_checks(db, as_of_date=last or args.cutoff)
            validate_quality_report("full", quality)
            if last:
                publish_ready(url, "US", last, last, connection=db)
        window.succeed(quality_report=quality)
        print(quality["status"], quality["failures"])
    finally:
        window.fail_if_open()


if __name__ == "__main__":
    main()
