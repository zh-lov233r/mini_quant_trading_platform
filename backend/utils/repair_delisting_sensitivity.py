"""Correct reviewed legacy literal-zero sensitivity metrics; never rerun a backtest."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.src.core.private_file import private_file
from backend.utils.market_data_maintenance_guard import normalize_dsn

METRIC = "delisting_last_close_sensitivity"
REASON = "counterfactual_not_simulated"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def correct_metrics(value):
    """Touch only confirmed zero placeholders and their reason, including copied metric objects."""
    result = deepcopy(value)
    if isinstance(result, list):
        return [correct_metrics(item) for item in result]
    if not isinstance(result, dict):
        return result
    if METRIC in result:
        old = result[METRIC]
        reasons = result.get("metric_unavailable_reasons", {})
        if not isinstance(reasons, dict):
            raise ValueError("Metric reasons must be an object")
        if old is None and reasons.get(METRIC) == REASON:
            return result
        if isinstance(old, bool) or not isinstance(old, (int, float)) or old != 0:
            raise ValueError("Only reviewed legacy numeric-zero sensitivity can be corrected")
        if METRIC in reasons and reasons[METRIC] != REASON:
            raise ValueError("A different sensitivity reason requires separate review")
        result[METRIC] = None
        result["metric_unavailable_reasons"] = {**reasons, METRIC: REASON}
    for key, item in list(result.items()):
        if key != "metric_unavailable_reasons":
            result[key] = correct_metrics(item)
    return result


def prepare(conn, experiment_id, run_ids, *, lock=False):
    experiment_id = UUID(str(experiment_id))
    run_ids = sorted({UUID(str(value)) for value in run_ids}, key=str)
    if not run_ids:
        raise ValueError("Explicit nonempty run IDs are required")
    suffix = " FOR UPDATE" if lock else ""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT current_database() AS database, current_schema() AS schema, "
                    "inet_server_addr()::text AS address, inet_server_port() AS port")
        target = cur.fetchone()
        cur.execute("SELECT id, research_topic_id FROM research_experiments WHERE id=%s", (experiment_id,))
        experiment = cur.fetchone()
        if experiment is None:
            raise ValueError("Experiment not found")
        if lock:
            cur.execute("SELECT id FROM research_topics WHERE id=%s FOR UPDATE", (experiment["research_topic_id"],))
            cur.execute("SELECT id FROM research_experiments WHERE id=%s FOR UPDATE", (experiment_id,))
        cur.execute("SELECT id,backtest_run_id,candidate_id,status,metrics FROM experiment_trials "
                    "WHERE experiment_id=%s AND backtest_run_id=ANY(%s) ORDER BY id" + suffix,
                    (experiment_id, run_ids))
        trials = cur.fetchall()
        if {row["backtest_run_id"] for row in trials} != set(run_ids) or len(trials) != len(run_ids):
            raise ValueError("Every reviewed run must belong to exactly one trial in this experiment")
        cur.execute("SELECT id,status,summary_metrics FROM strategy_runs WHERE id=ANY(%s) ORDER BY id" + suffix, (run_ids,))
        runs = cur.fetchall()
        if len(runs) != len(run_ids) or any(row["status"] != "completed" for row in runs + trials):
            raise ValueError("Only completed reviewed runs and trials can be corrected")
        if any(METRIC not in row["summary_metrics"] for row in runs):
            raise ValueError("A run without the legacy sensitivity field requires separate review")
        candidate_ids = sorted({row["candidate_id"] for row in trials if row["candidate_id"]}, key=str)
        cur.execute("SELECT id,aggregate_metrics FROM experiment_candidates "
                    "WHERE experiment_id=%s AND id=ANY(%s) ORDER BY id" + suffix, (experiment_id, candidate_ids))
        candidates = cur.fetchall()
        cur.execute("SELECT report FROM research_experiments WHERE id=%s", (experiment_id,))
        report = cur.fetchone()["report"]
        cur.execute("SELECT result_summary FROM experiment_rounds WHERE experiment_id=%s ORDER BY id", (experiment_id,))
        other_copies = [report, *[row["result_summary"] for row in cur.fetchall()]]
        if any(correct_metrics(value) != value for value in other_copies):
            raise ValueError("Experiment or round report contains legacy copies; review these before repair")
    rows = []
    inspected = {}
    for table, column, values in (("strategy_runs", "summary_metrics", runs),
            ("experiment_trials", "metrics", trials), ("experiment_candidates", "aggregate_metrics", candidates)):
        inspected[table] = len(values)
        for row in values:
            before = row[column]
            after = correct_metrics(before)
            if before != after:
                rows.append({"table": table, "column": column, "id": str(row["id"]),
                    "before": before, "after": after, "before_sha256": digest(before), "after_sha256": digest(after)})
    return {"target": target, "experiment_id": str(experiment_id), "run_ids": list(map(str, run_ids)),
        "metric": METRIC, "reason": REASON, "inspected": inspected, "rows": rows,
        "changed_rows": len(rows), "market_rows_changed": 0, "recomputations": 0}


def apply_review(conn, review, backup):
    conn.execute("SET LOCAL lock_timeout='5s'")
    current = prepare(conn, review["experiment_id"], review["run_ids"], lock=True)
    if current != review:
        raise ValueError("Target or reviewed metrics changed; repeat dry-run and review")
    descriptor = private_file(backup)
    with os.fdopen(descriptor, "w") as output:
        output.write(canonical(review) + "\n")
        output.flush()
        os.fsync(output.fileno())
    for row in current["rows"]:
        conn.execute(sql.SQL("UPDATE {} SET {}=%s WHERE id=%s").format(
            sql.Identifier(row["table"]), sql.Identifier(row["column"])), (Jsonb(row["after"]), UUID(row["id"])))
    return {"target": current["target"], "experiment_id": current["experiment_id"],
        "run_ids": current["run_ids"], "changed_rows": current["changed_rows"],
        "backup": str(backup.resolve()), "backup_sha256": hashlib.sha256(backup.read_bytes()).hexdigest(),
        "market_rows_changed": 0, "recomputations": 0}


def main():
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL"))
    parser.add_argument("--experiment-id", type=UUID)
    parser.add_argument("--run-id", action="append", type=UUID)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-database")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    if not args.database_url:
        parser.error("DATABASE_URL or --database-url is required")
    if args.manifest:
        if args.experiment_id or args.run_id:
            parser.error("Use either reviewed manifest or explicit experiment/run IDs")
        review = json.loads(args.manifest.read_text())
    else:
        if not args.experiment_id or not args.run_id:
            parser.error("--experiment-id and explicit --run-id values are required")
        review = None
    if args.apply and (not review or not args.backup or not args.expected_database):
        parser.error("Apply requires --manifest, --expected-database and a new --backup path")
    with psycopg.connect(normalize_dsn(args.database_url)) as conn:
        if not args.apply:
            conn.execute("SET TRANSACTION READ ONLY")
        current = prepare(conn, review["experiment_id"] if review else args.experiment_id,
                          review["run_ids"] if review else args.run_id)
        if args.apply:
            if current["target"]["database"] != args.expected_database or current["target"]["schema"] != "public":
                raise ValueError("Database/schema differs from the reviewed apply target")
            result = apply_review(conn, review, args.backup)
        else:
            result = current
        print(canonical(result))


if __name__ == "__main__":
    main()
