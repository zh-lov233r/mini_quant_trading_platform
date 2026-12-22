"""Audit economic-action groups or apply an evidence manifest without deleting vendor records."""
from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import sys

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))
from src.core.private_file import private_file
from src.services.corporate_action_service import (
    SOURCE_FIELDS, analyze_corporate_actions, canonical_json, group_key, inspect_corporate_actions,
    load_applicability_context, validate_resolution,
)

try:
    from backend.utils.market_data_maintenance_guard import normalize_dsn, require_market_data_maintenance_owner
except ModuleNotFoundError:
    from market_data_maintenance_guard import normalize_dsn, require_market_data_maintenance_owner


def target(conn) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT current_database() AS database, current_schema() AS schema, "
                    "inet_server_addr()::text AS address, inet_server_port() AS port")
        return cur.fetchone()


def read_groups(conn, instrument_ids=None) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT " + ", ".join(SOURCE_FIELDS) + " FROM corporate_actions "
                    "WHERE (%s::bigint[] IS NULL OR instrument_id = ANY(%s)) ORDER BY instrument_id,ex_date,id",
                    (instrument_ids, instrument_ids))
        grouped = {}
        for item in cur.fetchall():
            grouped.setdefault(group_key(item), []).append(item)
        return grouped


def prepare_manifest(conn, manifest: dict) -> list[tuple[dict, list[dict]]]:
    if manifest.get("target") != target(conn):
        raise ValueError("Manifest target differs from the current database, schema, address or port")
    reviews = manifest.get("resolutions")
    if not isinstance(reviews, list) or not reviews:
        raise ValueError("Manifest requires a non-empty resolutions list")
    grouped = read_groups(conn, sorted({int(item["instrument_id"]) for item in reviews}))
    context = load_applicability_context(conn, reviews)
    prepared = []
    seen = set()
    for review in reviews:
        key = int(review["instrument_id"]), date.fromisoformat(review["ex_date"]), review["action_family"]
        if key in seen:
            raise ValueError("Manifest repeats a source group")
        seen.add(key)
        if key not in grouped:
            raise ValueError("Manifest references a missing source group")
        validate_resolution(review, grouped[key], applicability_context=context.get(key[0]))
        prepared.append((review, grouped[key]))
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT to_regclass('corporate_action_resolutions') IS NOT NULL AS installed")
        existing = []
        if cur.fetchone()["installed"]:
            cur.execute("SELECT * FROM corporate_action_resolutions WHERE instrument_id = ANY(%s)",
                        (sorted({int(item["instrument_id"]) for item in reviews}),))
            existing = cur.fetchall()
    for item in reviews:
        raw = item["evidence"].get("reassessed_source")
        if raw is None:
            continue
        original = next((row for row in existing if row["source_fingerprint"] == raw
                         and row["instrument_id"] == item["instrument_id"]
                         and str(row["ex_date"]) == item["ex_date"]
                         and row["action_family"] == item["action_family"]), None)
        old = original["evidence"].get("applicability") if original else None
        new = item["evidence"]["applicability"]
        if (not old or old.get("kind") != new["kind"]
                or old.get("symbol_history_fingerprint") != item["evidence"].get("previous_history")
                or old.get("symbol_history_fingerprint") == new["symbol_history_fingerprint"]):
            raise ValueError("Reassessment requires a prior review of a different primary history")
    report = analyze_corporate_actions([row for group in grouped.values() for row in group], existing + reviews,
                                      applicability_context=context)
    reviewed_days = {key[:2] for key in seen}
    joint_issues = [issue for issue in report["issues"]
                    if (issue["instrument_id"], date.fromisoformat(issue["ex_date"])) in reviewed_days
                    and issue["error_code"].startswith("corporate_action_joint_")]
    if joint_issues:
        raise ValueError(joint_issues[0]["message"])
    return prepared


def apply_manifest(conn, manifest: dict, backup_path: Path) -> dict:
    """Caller holds the official maintenance owner; transaction commits outside this function."""
    conn.execute("SET LOCAL lock_timeout = '5s'")
    conn.execute("LOCK TABLE corporate_actions IN SHARE MODE")
    conn.execute("LOCK TABLE corporate_action_resolutions IN SHARE ROW EXCLUSIVE MODE")
    prepared = prepare_manifest(conn, manifest)
    previous = []
    new_reviews = []
    with conn.cursor(row_factory=dict_row) as cur:
        for review, _sources in prepared:
            key = (review["instrument_id"], review["ex_date"], review["action_family"], review["source_fingerprint"])
            cur.execute("SELECT * FROM corporate_action_resolutions WHERE instrument_id=%s AND ex_date=%s "
                        "AND action_family=%s AND source_fingerprint=%s", key)
            existing = cur.fetchone()
            if existing is not None:
                previous.append(existing)
                if any(canonical_json(existing[name]) != canonical_json(review[name])
                       for name in ("canonical_actions", "evidence", "reviewed_by")):
                    raise ValueError("An immutable resolution already exists with different review content")
            else:
                new_reviews.append(review)
        snapshot = dict(target=target(conn), sources=[row for _, group in prepared for row in group],
                        existing_resolutions=previous, manifest=manifest)
        descriptor = private_file(backup_path)
        with os.fdopen(descriptor, "w") as output:
            output.write(canonical_json(snapshot) + "\n")
        for review in new_reviews:
            cur.execute("""INSERT INTO corporate_action_resolutions
                (instrument_id,ex_date,action_family,source_fingerprint,canonical_actions,evidence,reviewed_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (review["instrument_id"], review["ex_date"], review["action_family"], review["source_fingerprint"],
                 Jsonb(review["canonical_actions"]), Jsonb(review["evidence"]), review["reviewed_by"]))
    return dict(inserted=len(new_reviews), already_applied=len(previous), raw_rows_changed=0,
                instrument_ids=sorted({int(review["instrument_id"]) for review, _ in prepared}),
                backup=str(backup_path.resolve()))


def main():
    load_dotenv(REPO_ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL") or os.getenv("SQLALCHEMY_DATABASE_URL"))
    parser.add_argument("--instrument-id", action="append", type=int)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--install-schema", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-database")
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--require-resolved", action="store_true", help="Exit nonzero on any unresolved group or missing schema")
    args = parser.parse_args()
    if not args.database_url:
        parser.error("DATABASE_URL or SQLALCHEMY_DATABASE_URL is required")
    if args.install_schema and args.manifest:
        parser.error("Install schema and apply resolutions as separate reviewed steps")
    if args.apply and not (args.install_schema or args.manifest):
        parser.error("--apply requires --install-schema or --manifest")
    if args.apply and not args.expected_database:
        parser.error("--apply requires --expected-database")
    if args.apply and args.manifest and not args.backup:
        parser.error("Resolution apply requires a new --backup path")
    if args.apply and args.manifest:
        require_market_data_maintenance_owner(args.database_url)
    with psycopg.connect(normalize_dsn(args.database_url)) as conn:
        if not args.apply:
            conn.execute("SET TRANSACTION READ ONLY")
        identity = target(conn)
        if args.apply and (identity["database"] != args.expected_database or identity["schema"] != "public"):
            raise ValueError("The database/schema differs from the reviewed apply target")
        if args.install_schema:
            before = conn.execute("SELECT to_regclass('corporate_action_resolutions')").fetchone()[0]
            if args.apply:
                conn.execute("SET LOCAL lock_timeout = '5s'")
                conn.execute((REPO_ROOT / "backend/utils/create_corporate_action_resolutions.sql").read_text())
            report = dict(target=identity, schema_present=bool(before), create_tables=[] if before else ["corporate_action_resolutions"],
                          raw_rows=conn.execute("SELECT count(*) FROM corporate_actions").fetchone()[0],
                          resolution_rows=conn.execute("SELECT count(*) FROM corporate_action_resolutions").fetchone()[0] if before else 0,
                          raw_rows_changed=0, applied=args.apply)
        elif args.manifest:
            manifest = json.loads(args.manifest.read_text())
            if args.apply:
                report = dict(target=identity, **apply_manifest(conn, manifest, args.backup))
            else:
                prepared = prepare_manifest(conn, manifest)
                report = dict(target=identity, reviewed_groups=len(prepared), raw_rows_changed=0, applied=False,
                              instrument_ids=sorted({int(item["instrument_id"]) for item, _ in prepared}))
        else:
            action_report = inspect_corporate_actions(conn, instrument_ids=args.instrument_id)
            report = dict(target=identity, **{key: value for key, value in action_report.items() if key != "actions"})
        print(canonical_json(report))
        if args.require_resolved and report.get("issues"):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
