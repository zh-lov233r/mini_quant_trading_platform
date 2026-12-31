"""Date-bounded, reviewed market events. Never infer a merger from a missing bar."""
from datetime import date
from sqlalchemy import select, text

from src.models.tables import MarketLifecycleReview


def require_settleable_window(db, ids: list[int], start: date, end: date, *, verified=()):
    review = MarketLifecycleReview
    rows = db.scalars(select(review).where(
        review.kind == "merger_pending", review.instrument_id.in_(ids),
        review.starts_on <= end, review.ends_on.is_(None) | (review.ends_on >= start),
    ).order_by(review.starts_on, review.instrument_id))
    for row in rows:
        if (row.instrument_id, row.symbol, row.share_class_figi, row.starts_on) in verified:
            continue
        raise ValueError(
            f"Merger review required for {row.symbol} (ID {row.instrument_id}), "
            f"risk window from {row.starts_on}. Verify settlement date, ratio, currency "
            f"and eligible price before retrying. Evidence: {row.evidence}"
        )


def unresolved_members(db, symbols, session=None, *, system_pool=False):
    # The live directory and symbol_history are PostgreSQL-managed market tables.
    if db.get_bind().dialect.name != "postgresql":
        return []
    rows = db.execute(text("""
        WITH requested AS (SELECT DISTINCT unnest(CAST(:symbols AS text[])) AS symbol),
        owners AS (
            SELECT h.symbol, count(DISTINCT h.instrument_id) AS n
            FROM symbol_history h JOIN requested r USING(symbol)
            WHERE h.source IS DISTINCT FROM 'superseded_estimate'
              AND (NOT :system_pool OR (h.is_primary AND
                   CASE WHEN CAST(:day AS date) IS NULL THEN h.valid_to IS NULL
                        ELSE CAST(:day AS date) BETWEEN h.valid_from AND COALESCE(h.valid_to,'infinity') END))
            GROUP BY h.symbol
        )
        SELECT r.symbol FROM requested r
        LEFT JOIN instruments i ON i.ticker_canonical=r.symbol
        LEFT JOIN owners o USING (symbol)
        WHERE i.id IS NULL OR NOT i.is_active OR o.n > 1
           OR NOT EXISTS (
               SELECT 1 FROM symbol_history h WHERE h.instrument_id=i.id
                 AND h.is_primary AND h.symbol=r.symbol
                 AND CASE WHEN CAST(:day AS date) IS NULL THEN h.valid_to IS NULL
                     ELSE CAST(:day AS date) BETWEEN h.valid_from AND COALESCE(h.valid_to,'infinity') END)
        ORDER BY r.symbol
    """), dict(symbols=list(symbols), day=session, system_pool=system_pool))
    return [row[0] for row in rows]


def require_live_members(db, symbols, session=None, *, system_pool=False):
    missing = unresolved_members(db, symbols, session, system_pool=system_pool)
    if missing:
        raise ValueError("Unresolved or reused symbols, verify basket identities: " + ", ".join(missing))


def reviewed_halts(db, symbols):
    if db.get_bind().dialect.name != "postgresql":
        return []
    return list(db.scalars(text("""
        SELECT DISTINCT i.ticker_canonical FROM market_lifecycle_reviews r
        JOIN instruments i ON i.id=r.instrument_id AND i.share_class_figi=r.share_class_figi
        WHERE i.ticker_canonical=ANY(:symbols) AND r.kind='halt'
          AND (now() AT TIME ZONE CASE i.locale WHEN 'cn' THEN 'Asia/Shanghai'
                                      ELSE 'America/New_York' END)::date
              BETWEEN r.starts_on AND COALESCE(r.ends_on,'infinity')
          AND NOT EXISTS (SELECT FROM eod_bars b WHERE b.instrument_id=i.id AND b.dt_ny>r.starts_on)
        ORDER BY i.ticker_canonical
    """), dict(symbols=list(symbols))))
