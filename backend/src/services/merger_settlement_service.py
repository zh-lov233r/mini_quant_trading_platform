"""Reviewed USD merger terms. Match historical share classes, never local numeric IDs."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from math import isfinite
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class Merger:
    symbol: str
    figi: str
    last_trade: date
    effective: date
    consideration: float  # USD per share for cash, successor shares per share for stock.
    source: str
    successor: str | None = None
    successor_figi: str | None = None


REVIEWED_MERGERS = (
    Merger("HMSY", "BBG001S6RBS9", date(2021, 3, 31), date(2021, 4, 1), 37.0,
           "https://nasdaqtrader.com/TraderNews.aspx?id=ECA2021-50"),
    Merger("RPAI", "BBG001SNFH93", date(2021, 10, 21), date(2021, 10, 22), 0.623,
           "https://www.sec.gov/Archives/edgar/data/1222840/000110465921128999/tm2130475d5_8k.htm",
           "KRG", "BBG001S64LR3"),
    # Hudson traded as HSON at settlement. Its later use of STRR is a separate rename.
    Merger("STRR", "BBG001SFBBM2", date(2025, 8, 21), date(2025, 8, 22), 0.23,
           "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2025-434",
           "HSON", "BBG001SGFTT0"),
    Merger("MCW", "BBG011FS2K56", date(2026, 5, 18), date(2026, 5, 19), 7.0,
           "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-321"),
    # The new common shares retained the ticker, but have a different share-class FIGI.
    Merger("NG", "BBG001S5ZT85", date(2026, 12, 1), date(2026, 12, 2), 1.0,
           "https://www.sec.gov/Archives/edgar/data/1173420/000110465926133121/tm2630730d9_8k12b.htm",
           "NG", "BBG026NQCBB1"),
)
CASH_REASON = "merger_cash_settlement"
STOCK_REASON = "merger_stock_liquidation"


def _positive(value: Any, field: str) -> float:
    if value is None or not isfinite(float(value)) or float(value) <= 0:
        raise ValueError(f"Missing or invalid merger {field}")
    return float(value)


def load_merger_settlements(db: Session, ids: list[int], start: date, end: date) -> list[dict[str, Any]]:
    """Resolve point-in-time prices once under the market read lock, including cache hits."""
    from src.services.market_lifecycle_service import require_settleable_window
    require_settleable_window(db, ids, start, end)
    events = []
    for term in REVIEWED_MERGERS:
        if not start <= term.effective <= end:
            continue
        rows = list(db.execute(text("""
            SELECT i.id, i.share_class_figi, i.currency, i.delisted_at, h.symbol, b.close_u, b.close_fa
            FROM instruments i
            LEFT JOIN symbol_history h ON h.instrument_id=i.id AND h.is_primary
              AND h.valid_from<=:day AND (h.valid_to IS NULL OR h.valid_to>=:day)
            LEFT JOIN eod_bars b ON b.instrument_id=i.id AND b.dt_ny=:day
            WHERE i.id=ANY(:ids) AND (i.share_class_figi=:figi OR h.symbol=:symbol)
        """), dict(day=term.last_trade, ids=ids, figi=term.figi, symbol=term.symbol)).mappings())
        if not rows:
            continue
        row = rows[0]
        if (len(rows) != 1 or row["share_class_figi"] != term.figi or row["currency"] != "USD"
                or row["symbol"] != term.symbol
                or (row["delisted_at"] is not None and row["delisted_at"] < term.effective)):
            raise ValueError(f"Unverified merger identity for {term.symbol}")
        # Holdings use the loader's adjusted price units. Never convert the successor
        # using its adjusted open, which can include unrelated later distributions.
        raw = _positive(row["close_u"], f"{term.symbol} final close")
        scale = 1.0 if row["close_fa"] is None else _positive(row["close_fa"], "adjusted close") / raw
        value = term.consideration
        event = dict(date=term.effective.isoformat(), instrument_id=int(row["id"]),
                     symbol=term.symbol, kind="stock" if term.successor else "cash",
                     source=term.source, consideration=value, price_scale=scale)
        if term.successor:
            successor = db.execute(text("""
                SELECT i.id, b.open_u FROM instruments i
                JOIN symbol_history h ON h.instrument_id=i.id AND h.is_primary
                  AND h.valid_from<=:day AND (h.valid_to IS NULL OR h.valid_to>=:day)
                JOIN eod_bars b ON b.instrument_id=i.id AND b.dt_ny=:day
                WHERE i.share_class_figi=:figi AND h.symbol=:symbol AND i.currency='USD'
            """), dict(day=term.effective, figi=term.successor_figi, symbol=term.successor)).mappings().one_or_none()
            if successor is None:
                raise ValueError(f"Missing verified merger open for {term.successor} on {term.effective}")
            opening = _positive(successor["open_u"], f"{term.successor} open")
            value *= opening
            event.update(successor=term.successor, successor_id=int(successor["id"]), successor_open=opening)
        event["price"] = _positive(value * scale, "per-share consideration")
        events.append(event)

    # An unreviewed vendor merger must not be silently interpreted as a worthless delisting.
    known = {(event["instrument_id"], event["date"]) for event in events}
    for instrument_id, day, ticker in db.execute(text("""
        SELECT instrument_id, ex_date, i.ticker_canonical FROM corporate_actions a JOIN instruments i ON i.id=a.instrument_id
        WHERE instrument_id=ANY(:ids) AND action_type='merger' AND ex_date BETWEEN :start AND :end
        ORDER BY ex_date, instrument_id
    """), dict(ids=ids, start=start, end=end)):
        if (instrument_id, day.isoformat()) not in known:
            raise ValueError(f"Merger terms need review for instrument {instrument_id} ({ticker}) on {day}. Verify consideration and price before retrying.")
    return events
