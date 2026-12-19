"""Paged buy-signal stocks, using only the scan's frozen identities and metadata."""
from uuid import UUID

from sqlalchemy import String, cast, func, or_, select

from src.models.tables import SignalObservation, SignalScanStrategyRun


def stock_results(db, scan, limit=50, offset=0, q="", strategy_run_id=None):
    observation = SignalObservation
    members = {member["instrument_id"]: member for member in scan.manifest["members"]}
    conditions = [observation.scan_id == scan.id, observation.direction == "bullish",
                  observation.passes_signal_filters.is_(True)]
    if strategy_run_id is not None:
        conditions.append(observation.strategy_run_id == strategy_run_id)
    query = q.strip().lower()
    if query:
        named = [identity for identity, member in members.items() if query in (member.get("name") or "").lower()]
        conditions.append(or_(func.lower(observation.symbol_as_of).contains(query, autoescape=True),
                              observation.instrument_id.in_(named)))
    matching = select(observation.instrument_id, func.min(observation.symbol_as_of).label("symbol"),
                      func.count().label("signal_count")).where(*conditions).group_by(observation.instrument_id).subquery()
    total = db.scalar(select(func.count()).select_from(matching))
    page = db.execute(select(matching).order_by(matching.c.symbol, matching.c.instrument_id)
                      .offset(offset).limit(limit)).mappings().all()
    items = [{**row, "name": members[row["instrument_id"]].get("name"), "strategies": []} for row in page]
    if not items:
        return {"items": [], "total": total}
    by_instrument = {item["instrument_id"]: item for item in items}
    hits = select(observation.instrument_id, observation.strategy_run_id, func.count().label("signal_count"),
                  func.min(cast(observation.id, String)).label("signal_id")).where(
        *conditions, observation.instrument_id.in_(by_instrument)).group_by(
        observation.instrument_id, observation.strategy_run_id).subquery()
    child = SignalScanStrategyRun
    for row in db.execute(select(hits, child.strategy_id, child.strategy_type, child.version,
                                 child.runtime["name"].as_string().label("name"))
                          .join(child, child.id == hits.c.strategy_run_id)
                          .order_by(child.strategy_type, child.id)).mappings():
        by_instrument[row["instrument_id"]]["strategies"].append({
            **{key: value for key, value in row.items() if key != "instrument_id"},
            "strategy_run_id": str(row["strategy_run_id"]), "strategy_id": str(row["strategy_id"]),
            "signal_id": str(UUID(row["signal_id"])),
        })
    return {"items": items, "total": total}
