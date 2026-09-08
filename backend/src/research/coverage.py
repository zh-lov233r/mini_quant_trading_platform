"""Read-only coverage against the exact feature projection consumed by backtests."""
from datetime import date, timedelta
from uuid import UUID
from src.models.tables import StockBasket
from src.research.service import get, guard_window, bounded, catalog_entry
from src.services.backtest_universe_service import resolve_backtest_universe
from src.services.columnar_market_data_loader import FEATURE_RANGE_SQL
from src.services.strategy_registry import required_feature_keys


def check_coverage(db, basket_id, strategy_type, start_date:date, end_date:date):
    guard_window(db,start_date,end_date)
    if end_date<start_date or (end_date-start_date).days>3653:raise ValueError("Use an ordered date window of at most ten years")
    basket=get(db,StockBasket,UUID(basket_id));catalog=catalog_entry(strategy_type)
    resolved=resolve_backtest_universe(db,basket.symbols,start_date=start_date-timedelta(days=400),end_date=end_date)
    ids=resolved.instrument_ids
    features=required_feature_keys(strategy_type,catalog["defaults"])
    # Identifiers come exclusively from the native descriptor, never from tool arguments.
    projections=', '.join(f'count(*) FILTER (WHERE "{name}" = \'NaN\'::float8) AS "{name}"' for name in features)
    conn=db.connection().connection.driver_connection
    with conn.cursor() as cursor:
        cursor.execute('SELECT count(*), '+projections+' FROM ('+FEATURE_RANGE_SQL+') prepared',
            {"instrument_ids":ids,"start_date":start_date,"end_date":end_date})
        counts=cursor.fetchone()
        cursor.execute('SELECT count(*),count(distinct instrument_id),count(distinct dt_ny) FROM eod_bars WHERE instrument_id=ANY(%s) AND dt_ny BETWEEN %s AND %s',(ids,start_date,end_date))
        bars,instruments,dates=cursor.fetchone()
        cursor.execute('SELECT id FROM unnest(%s::bigint[]) id WHERE NOT EXISTS (SELECT 1 FROM eod_bars WHERE instrument_id=id AND dt_ny BETWEEN %s AND %s) LIMIT 200',(ids,start_date,end_date))
        missing=[r[0] for r in cursor.fetchall()]
    missing_features={k:int(v) for k,v in zip(features,counts[1:]) if v}
    return bounded({"basket_id":basket_id,"strategy_type":strategy_type,"start_date":start_date,"end_date":end_date,
        "instrument_count":len(ids),"instruments_with_bars":instruments,"observed_dates":dates,"bar_count":bars,
        "prepared_row_count":counts[0],"missing_feature_rows":bars-counts[0],"missing_features":missing_features,
        "missing_instruments":missing,"missing_instrument_count":len(ids)-instruments,
        "readiness":"incomplete" if missing or missing_features or counts[0]!=bars or not bars else "observed_bars_complete",
        "calendar_readiness":"not_assessed","note":"Coverage uses existing bars and exact predecessor features. It does not certify missing market sessions or run a repair."})
