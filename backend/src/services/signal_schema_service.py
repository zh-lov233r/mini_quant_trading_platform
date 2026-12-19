"""Read-only deployment checks; schema installation is an explicit operator action."""
from sqlalchemy import inspect
from src.models.tables import Base


def missing_signal_tables(db):
    required={name for name in Base.metadata.tables if name.startswith("signal_")}
    inspector = inspect(db.connection())
    present = set(inspector.get_table_names())
    missing = required - present
    if "signal_scan_plans" in present:
        columns = {column["name"]: column for column in inspector.get_columns("signal_scan_plans")}
        missing.update(f"signal_scan_plans.{name}" for name in ("universe_mode", "version_policy") if name not in columns)
        if not columns["basket_id"]["nullable"]:
            missing.add("signal_scan_plans.basket_id_nullable")
    return sorted(missing)
