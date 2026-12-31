"""Read published SRLab ledgers only. Preview first, pin the preview digest before applying."""
import argparse
from collections import Counter
import csv
from datetime import date
import json
import math
from pathlib import Path
import re
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session
from src.core.db import engine
from src.models.tables import ExperimentTrial, ResearchExperiment, StrategyRun, ParameterExploration
from src.services.parameter_archive import fingerprint, stored_key
from src.services.exploration_screening import historical_screenings, merge_screening
from utils.srlab_screening import lab_screenings


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def ledger(path):
    with path.open(encoding="utf-8-sig") as stream:
        return json.load(stream, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))


def lab_records(root):
    base = root / "transition-stop-capital/20261221-2239"
    windows = {r["tag"]: r for r in rows(base / "analysis/windows.csv")}
    batches = [
        ("SR r12", root/"report/candidates.csv", [root/"results"]),
        ("SR r12", root/"report/check_2025.csv", [root/"results"]),
        ("transition", base/"analysis/results.csv", [base/"recheck", base/"results"]),
        ("next01", base/"next01/metrics.csv", [base/"next01"]),
        ("freq02", base/"freq02/all.csv", [base/"freq02"]),
        ("freq02-common", base/"freq02/common/metrics.csv", [base/"freq02/common"]),
    ]
    for name in ("atr-t70-01", "t70-stability-01", "t70-local-01"):
        batches.append((name, root/name/"analysis/metrics.csv", [root/name/"verified"]))
    for batch, report, folders in batches:
        for row in rows(report):
            identity = row.get("run") or row["id"]
            if not re.fullmatch(r"[\w.-]+", identity):
                raise ValueError(identity)
            for folder in folders:
                path = folder / (identity + ".json")
                if path.is_file():
                    item = ledger(path)
                    if row.get("hash", item["hash"]) == item["hash"]:
                        break
            else:
                raise ValueError(f"No matching ledger for {batch}/{identity}")
            if not math.isclose(float(row["total_return"]), item["summary"]["total_return"], abs_tol=1e-9):
                raise ValueError(f"Report differs from ledger: {path}")
            yield batch, path, item, windows.get(item["tag"])
    for name in ("control", "fixed"):
        path = root / "merger" / (name + ".json")
        yield "merger", path, ledger(path), None


def lab_index(root):
    index = {}
    for batch, path, row, window in lab_records(root):
        options = row.get("options")
        dates = ([options["start_date"], options["end_date"]] if options else [window["start"], window["end"]])
        start, end = map(date.fromisoformat, dates)
        params = row["params"]
        metrics = row["summary"]
        if start > end or not isinstance(params["signal"], dict) or not isinstance(params["risk"], dict):
            raise ValueError(path)
        if not all(math.isfinite(metrics[k]) for k in ("total_return", "max_drawdown", "initial_cash")):
            raise ValueError(path)
        cost = float(row["cost"])
        if cost not in (1, 2):
            raise ValueError(path)
        conditions = {
            "start": str(start), "end": str(end), "cash": metrics["initial_cash"],
            "commission": options["commission_bps"] if options else cost,
            "minimum": options["commission_min"] if options else 0,
            "slippage": options["slippage_bps"] if options else 5 * cost,
            "benchmark": "SPY", "data": row.get("input"), "engine": row.get("binary") or row.get("build"),
            "settlement": row.get("settlement"), "terms": row.get("terms"),
            "excluded": window["excluded"] if window and not options else None,
            "common_exclusions": [5981, 5024] if batch == "freq02-common" else [],
        }
        # Experimental ATR and width overrides live outside the registered strategy schema.
        params = {**params, "lab": {"period": row.get("period", 14), "width": row.get("width"),
                                    "distance": row.get("dist")}}
        key = fingerprint(["srlab", params, conditions, row["hash"]])
        record = index.setdefault(key, {"params": params, "conditions": conditions, "metrics": {
            k: metrics.get(k) for k in ("total_return", "annualized_return", "max_drawdown", "sharpe",
                                       "trade_count", "delisting_zero_write_off")},
            "ledger": row["hash"], "origins": []})
        if metrics["total_return"] != record["metrics"]["total_return"]:
            raise ValueError(f"Conflicting ledger: {path}")
        origin = {"batch": batch, "name": row.get("model") or row.get("variant") or row["id"],
                  "path": path.relative_to(root).as_posix()}
        if origin not in record["origins"]:
            record["origins"].append(origin)
    return index


def add_records(db, additions, lab, trials, screenings=None):
    for key in sorted(additions):
        # Omit lab on platform rows. Explicit None encodes JSON null, not SQL NULL.
        row = ParameterExploration(key=key)
        if key in lab:
            row.lab = lab[key]
        else:
            row.trial_id = UUID(trials[key])
        if screenings and key in screenings:
            row.screening = screenings[key]
        db.add(row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--apply", metavar="PREVIEW_SHA256")
    args = parser.parse_args()
    lab = lab_index(args.root)
    lab_results = lab_screenings(args.root, lab)
    with Session(engine) as db:
        if not args.apply:
            db.execute(text("SET TRANSACTION READ ONLY"))
        target = list(db.execute(text("select current_database(),current_schema(),host(inet_server_addr()),inet_server_port()")).one())
        exists = db.scalar(text("select to_regclass('parameter_explorations') is not null"))
        if exists and args.apply:
            db.execute(text("LOCK TABLE parameter_explorations IN SHARE ROW EXCLUSIVE MODE"))
        current = {r.key: r for r in db.execute(text(
            "select key,lab,decision,reason,force_reason,to_jsonb(p)->'screening' as screening "
            "from parameter_explorations p"))} if exists else {}
        trials, historical_keys, experiments = {}, {}, {}
        for t, e, run in db.execute(select(ExperimentTrial, ResearchExperiment, StrategyRun)
                .join(ResearchExperiment, ExperimentTrial.experiment_id == ResearchExperiment.id)
                .outerjoin(StrategyRun, ExperimentTrial.backtest_run_id == StrategyRun.id)
                .where(ExperimentTrial.status == "completed").order_by(ExperimentTrial.finished_at, ExperimentTrial.id)):
            key = stored_key(t, e, run)
            if key:
                trials[key] = str(t.id)
                historical_keys[t.id] = key
                experiments[e.id] = e
        additions = (lab.keys() | trials.keys()) - current.keys()
        screenings = {k: {"lab": v} for k, v in lab_results.items()}
        for key, scope, verdict in historical_screenings(db, experiments, historical_keys):
            if key not in trials:
                continue
            existing = current[key].screening if key in current else None
            if existing and scope in existing:
                screenings[key] = existing
                continue
            screenings[key] = merge_screening(screenings.get(key, existing), scope, verdict)
        updates = {k for k in lab.keys() & current.keys() if current[k].lab != lab[k]}
        updates.update(k for k in screenings.keys() & current.keys() if current[k].screening != screenings[k])
        preview = {"target": target, "table_exists": exists, "published": sum(len(x["origins"]) for x in lab.values()),
                   "lab_decisions": Counter(x["decision"] for x in lab_results.values()),
                   "manual_preserved": sum(r.decision != "pending" or bool(r.force_reason) for r in current.values()),
                   "lab": len(lab), "platform": len(trials), "insert": len(additions), "update": len(updates),
                   "start": min(x["conditions"]["start"] for x in lab.values()),
                   "end": max(x["conditions"]["end"] for x in lab.values())}
        token = fingerprint([preview, lab, trials, screenings, sorted(additions), sorted(updates),
                             {k: [r.decision, r.reason, r.force_reason, r.screening] for k, r in current.items()}])
        print(json.dumps({**preview, "preview": token}))
        if not args.apply:
            return
        if token != args.apply or target[1] != "public" or target[2] not in ("127.0.0.1", "::1"):
            raise SystemExit("Preview mismatch or non-local target")
        db.execute(text(Path(__file__).with_name("create_parameter_explorations.sql").read_text(encoding="utf-8")))
        add_records(db, additions, lab, trials, screenings)
        for key in sorted(updates):
            row = db.get(ParameterExploration, key)
            if key in lab:
                row.lab = lab[key]
            row.screening = screenings[key]
        db.commit()


if __name__ == "__main__":
    main()
