"""Unattended local market maintenance, never starts the Quant application."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

import psycopg
from psycopg.conninfo import conninfo_to_dict
import requests

from backend.utils import run_daily_market_backfill as daily
from backend.utils import signal_market_state as sessions
from backend.utils import import_tushare_a_share as cn
from backend.utils import backfill_missing_eod_from_massive as us
from backend.utils.check_market_data_quality import run_checks, should_fail

ROOT = Path(__file__).resolve().parents[2]
LOG = ROOT.parent / "Logs"
TARGET = ("127.0.0.1", "5433", "quant", "hzy")
TABLES = ("eod_bars", "daily_features", "corporate_actions", "corporate_action_resolutions",
          "instruments", "symbol_history", "market_data_maintenance_state", "signal_market_sessions",
          "signal_data_ready", "instrument_market_caps", "support_resistance_materializations")
DAY = timedelta(days=1)
ZONES = {"US":"America/New_York", "CN":"Asia/Shanghai"}
KEYS = {"US":"MASSIVE_API_KEY", "CN":"TUSHARE_TOKEN"}


def check_dsn(url):
    params = conninfo_to_dict(sessions.dsn(url))
    if tuple(params.get(k) for k in ("host","port","user","dbname")) != TARGET:
        raise ValueError("Unexpected database configuration")


def ensure_database(url):
    if not (LOG / "accepted.txt").is_file():
        raise ValueError("Missing restore acceptance")
    check_dsn(url)
    for attempt in range(3):
        try:
            db = psycopg.connect(sessions.dsn(url), connect_timeout=4, options="-c default_transaction_read_only=on")
        except psycopg.OperationalError as exc:
            if exc.sqlstate not in (None, "57P03") or any(s in str(exc).lower() for s in ("password","authentication","pg_hba")):
                raise
            if attempt == 2:
                raise
            if attempt == 0:
                print("Database unavailable. Starting db.cmd only.",flush=True)
                env = {k:v for k,v in os.environ.items() if k not in KEYS.values()}
                subprocess.run([str(ROOT / "db.cmd")],cwd=ROOT,check=True,timeout=120,env=env,
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            time.sleep(5)
            continue
        with db:
            identity = db.execute("""SELECT host(inet_server_addr()), inet_server_port()::text, current_user,
                current_database(), current_schema(), system_identifier::text, pg_is_in_recovery()
                FROM pg_control_system()""").fetchone()
            if identity != (*TARGET, "public", "7721159264056407972", False):
                raise ValueError("Wrong database identity")
            missing = db.execute("SELECT name FROM unnest(%s::text[]) name WHERE to_regclass(name) IS NULL",
                                 (list(TABLES),)).fetchall()
            if missing:
                raise ValueError("Missing market tables")
            return db.execute("SELECT status FROM market_data_maintenance_state WHERE id=1").fetchone()[0]


def cutoff(market, now):
    local = now.astimezone(ZoneInfo(ZONES[market]))
    return local.date() if local.hour >= (20 if market == "US" else 19) else local.date()-DAY


def last_dates(url, market):
    with psycopg.connect(sessions.dsn(url), options="-c default_transaction_read_only=on") as db:
        return db.execute("""SELECT (SELECT max(session_date) FROM signal_data_ready WHERE market=%s AND valid),
            (SELECT max(b.dt_ny) FROM eod_bars b JOIN instruments i ON i.id=b.instrument_id WHERE currency=%s),
            (SELECT max(session_date) FROM signal_market_sessions WHERE market=%s)""",
            (market, "USD" if market=="US" else "CNY", market)).fetchone()


def retry_probe(fn):
    for attempt in range(3):
        try:
            return fn()
        except (requests.ConnectionError,requests.Timeout,requests.HTTPError) as error:
            if isinstance(error,requests.HTTPError) and error.response.status_code not in (429,500,502,503,504):
                raise
            if attempt == 2:
                raise
            time.sleep(15*(attempt+1))


def probe(market, day):
    if market == "US":
        data = us._fetch_grouped_daily({"Authorization":"Bearer "+os.environ[KEYS[market]]},day)
        if "SPY" not in data or not data["SPY"].close_u or data["SPY"].close_u <= 0:
            raise ValueError("Missing US benchmark or unpublished session")
        print("Massive raw benchmark and date verified",day,"symbols",len(data))
        return "SPY", data["SPY"].close_u, None
    else:
        client = cn.TushareClient(os.environ[KEYS[market]])
        rows,factors = cn._daily_rows(client,day,{"600000.SH"})
        if len(rows)!=1 or rows[0]["trade_date"]!=day.strftime("%Y%m%d") or factors["600000.SH"]<=0:
            raise ValueError("Missing CN benchmark or factor")
        bar = cn.normalize_bar(rows[0],instrument_id=1,adj_factor=factors["600000.SH"])
        print("Tushare raw benchmark, date and factor verified",day)
        return "600000.SH",bar.close_u,bar.adj_factor


def verify_sample(url, market, day):
    from math import isclose
    ticker,price,factor = retry_probe(lambda:probe(market,day))
    with psycopg.connect(sessions.dsn(url),options="-c default_transaction_read_only=on") as db:
        rows = db.execute("""SELECT b.close_u,b.bwd_factor FROM eod_bars b JOIN instruments i
            ON i.id=b.instrument_id WHERE i.ticker_canonical=%s AND i.currency=%s AND b.dt_ny=%s""",
            (ticker,"USD" if market=="US" else "CNY",day)).fetchall()
    if len(rows)!=1 or not isclose(rows[0][0],price) or (factor is not None and not isclose(rows[0][1],factor)):
        raise ValueError(f"Review {ticker} source or adjustment differences for {day}")


def verify_cn_overlap(url, client, day):
    """Do not splice a newly revised Tushare factor series onto the old one."""
    from math import isclose
    stamp = day.strftime("%Y%m%d")
    rows = retry_probe(lambda: client.query("adj_factor", params={"trade_date": stamp},
                                            fields=cn.ADJ_FACTOR_FIELDS))
    factors = {row["ts_code"]: float(row["adj_factor"]) for row in rows if row["trade_date"] == stamp}
    if not 0 < len(rows) < 6000 or len(factors) != len(rows):
        raise ValueError(f"Incomplete or duplicate adjustment snapshot for {day}")
    with psycopg.connect(sessions.dsn(url), options="-c default_transaction_read_only=on") as db:
        stored = db.execute("""SELECT i.ticker_canonical, b.bwd_factor FROM eod_bars b
            JOIN instruments i ON i.id=b.instrument_id WHERE b.dt_ny=%s AND b.vendor='tushare'
              AND i.currency='CNY' AND i.asset_type='CS' ORDER BY i.id""", (day,)).fetchall()
    changed = [t for t, factor in stored if t not in factors or not isclose(factors[t], factor)]
    if changed or not stored:
        raise ValueError(f"Review CN factor history through {day}, mismatches={len(changed)} sample={changed[:5]}")
    print("CN factor overlap verified", day, len(stored))


def child(module, args, market):
    env = os.environ.copy()
    env.update(QUANT_WINDOWS_MARKET=market, PAPER_TRADING_SCHEDULER_ENABLED="false",
               PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS="false")
    result = subprocess.Popen([sys.executable,"-u","-m","backend.utils."+module,*args],cwd=ROOT,env=env,
                              stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding="utf-8",errors="replace")
    with result:
        for line in result.stdout:
            print(daily.redact_error(line.rstrip()),flush=True)
    if result.returncode:
        raise RuntimeError(f"{module} exit {result.returncode}")


def audit(url,market,through):
    ready,latest,calendar = last_dates(url,market)
    print(market,"ready",ready,"last bar",latest,"last calendar",calendar)
    with psycopg.connect(sessions.dsn(url),options="-c default_transaction_read_only=on") as db:
        report = run_checks(db,market=market,as_of_date=through,validation_scope="full")
    print(daily.redact_error(json.dumps(report,default=str,ensure_ascii=False)),flush=True)
    if should_fail(report,strict=False) or not ready or ready!=latest:
        return False
    sessions.require_sessions(url,market,ready,max(ready,through),published=True)
    return True


def weekly(url,now):
    with psycopg.connect(sessions.dsn(url),options="-c default_transaction_read_only=on") as db:
        for market,currency in (("US","USD"),("CN","CNY")):
            print(market, "caps total, latest retrieval, older than 7 days",
                  db.execute("""SELECT count(*),max(retrieved_at),count(*) FILTER (WHERE retrieved_at<now()-interval '7 days')
                    FROM instrument_market_caps WHERE currency=%s""",(currency,)).fetchone())
            today = now.astimezone(ZoneInfo(ZONES[market])).date()
            sessions.require_sessions(url,market,today,today+7*DAY)


def update(url,market,through,mode):
    if not os.environ.get(KEYS[market]):
        raise ValueError("Missing "+KEYS[market])
    ready, latest, calendar = last_dates(url,market)
    if latest is None:
        raise ValueError("No local baseline")
    if mode in ("Probe","Catchup"):
        verify_sample(url,market,latest)
        if mode=="Probe":
            return
    if mode=="Daily" and (not ready or ready!=latest):
        raise ValueError("Initial catch-up required")
    if market=="US":
        if calendar is None or calendar < through+7*DAY:
            retry_probe(lambda:sessions.sync_us_calendar(url))
        start = (ready+DAY) if mode=="Daily" else min(ready or latest,latest)-timedelta(days=59)
        days = sessions.require_sessions(url,market,start,through)
    else:
        start = (ready or latest)+DAY
        client = cn.TushareClient(os.environ[KEYS[market]])
        days = retry_probe(lambda:cn._trade_dates(client,start,through)) if start<=through else []
    if not days:
        print(market, "No due session",start,through)
        if ready:
            sessions.require_sessions(url,market,ready,max(ready,through),published=True)
        elif mode=="Catchup":
            raise ValueError("Baseline not published")
        return
    if days != sorted(set(days)) or days[0]<start or days[-1]>through:
        raise ValueError("Unexpected trading dates")
    if market == "CN":
        verify_cn_overlap(url, client, latest)
    retry_probe(lambda:probe(market,days[-1]))
    print(market,"scope",start,days[-1],"sessions",len(days),flush=True)
    batches = [days] if market=="US" else [days[i:i+20] for i in range(0,len(days),20)]
    for batch in batches:
        args = ["--start-date",str(start),"--end-date",str(batch[-1])]
        if market=="CN":
            child("import_tushare_a_share",["plan",*args],market)
            child("import_tushare_a_share",["apply",*args],market)
        else:
            child("run_daily_market_backfill",args,market)
        sessions.require_sessions(url,market,start,batch[-1],published=True)
        start = batch[-1]+DAY
    if not audit(url,market,through):
        raise ValueError("Post-run audit failed")


def main():
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=["Check","Probe","Catchup","Daily","Audit","Weekly"])
    p.add_argument("market",choices=["US","CN"])
    args=p.parse_args()
    os.environ.update(PAPER_TRADING_SCHEDULER_ENABLED="false", PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS="false",
                      PAPER_TRADING_RECONCILIATION_ENABLED="false",SIGNAL_SCAN_SCHEDULER_ENABLED="false")
    url=os.environ["DATABASE_URL"]
    status=ensure_database(url)
    now=datetime.now(timezone.utc)
    print(now.isoformat(),args.mode,args.market,"database verified",status,"trading disabled",flush=True)
    if args.mode=="Check":
        print(last_dates(url,args.market))
    elif args.mode=="Weekly":
        weekly(url,now)
    elif args.mode=="Audit":
        if not audit(url,args.market,cutoff(args.market,now)) or status!="ready":
            raise ValueError("Quality or readiness blocked")
    elif status!="ready" and args.mode!="Probe":
        raise RuntimeError("Shared maintenance not ready. Review previous failure first.")
    else:
        update(url,args.market,cutoff(args.market,now),args.mode)


if __name__=="__main__":
    try:
        main()
    except (ValueError, RuntimeError, KeyError, OSError, psycopg.Error, subprocess.SubprocessError) as exc:
        print(type(exc).__name__,daily.redact_error(str(exc))[:1000],flush=True)
        sys.exit(1)
