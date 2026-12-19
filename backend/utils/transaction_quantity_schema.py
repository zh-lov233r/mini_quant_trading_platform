"""Inspect, or explicitly widen, public.transactions.qty without changing its values."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from sqlalchemy import text
from sqlalchemy.engine import Connection


def preflight(connection: Connection, expected_database: str) -> dict:
    target = dict(connection.execute(text("""
        SELECT current_database() AS database, inet_server_addr()::text AS address,
               inet_server_port() AS port
    """)).mappings().one())
    if target["database"] != expected_database:
        raise ValueError("Connected database differs from --expected-database")
    column = connection.execute(text("""
        SELECT format_type(atttypid, atttypmod) AS type,
               atttypid = 'numeric'::regtype AS is_numeric,
               atttypmod = -1 AS unlimited_scale
        FROM pg_attribute
        WHERE attrelid = 'public.transactions'::regclass
          AND attname = 'qty' AND NOT attisdropped
    """)).mappings().one()
    if not column["is_numeric"]:
        raise ValueError("public.transactions.qty must already be NUMERIC")
    constraints = [dict(row) for row in connection.execute(text("""
        SELECT conname AS name, pg_get_constraintdef(oid) AS definition
        FROM pg_constraint WHERE conrelid = 'public.transactions'::regclass
        ORDER BY conname
    """)).mappings()]
    rows = dict(connection.execute(text("""
        SELECT count(*) AS count, min(qty) AS minimum, max(qty) AS maximum,
               sum(qty) AS total FROM public.transactions
    """)).mappings().one())
    return {"target": target, "table": "public.transactions", "column": "qty",
            "current_type": column["type"], "needs_upgrade": not column["unlimited_scale"],
            "rows": rows, "constraints": constraints}


def apply_upgrade(connection: Connection, expected_database: str) -> dict:
    # The caller owns the transaction and must stop writers and back up before applying.
    before = preflight(connection, expected_database)
    if before["needs_upgrade"]:
        connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        connection.execute(text("LOCK TABLE public.transactions IN ACCESS EXCLUSIVE MODE"))
        before = preflight(connection, expected_database)
        connection.execute(text("ALTER TABLE public.transactions ALTER COLUMN qty TYPE NUMERIC"))
    after = preflight(connection, expected_database)
    if before["rows"] != after["rows"] or before["constraints"] != after["constraints"]:
        raise RuntimeError("Quantity values or constraints changed; roll back the transaction")
    return {"before": before, "after": after, "changed": before["needs_upgrade"],
            "inserted_or_deleted_rows": 0, "market_data_rows_changed": 0}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-database", required=True,
                        help="Exact database name reviewed for this operation")
    parser.add_argument("--apply", action="store_true",
                        help="Apply after backing up and stopping writers; default is read-only")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "backend"))
    from dotenv import load_dotenv
    load_dotenv(root / ".env", override=False)
    from src.core.db import engine
    with engine.begin() as connection:
        if args.apply:
            report = apply_upgrade(connection, args.expected_database)
        else:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            report = preflight(connection, args.expected_database)
        report["mode"] = "apply" if args.apply else "read_only_preflight"
    print(json.dumps(report, default=str, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
