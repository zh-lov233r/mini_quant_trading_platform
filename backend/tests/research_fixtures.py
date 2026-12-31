from src.models.tables import ResearchProject


def create_project(db):
    project = ResearchProject(name='Research fixture', goal='Exercise the research contract', background='', scope='')
    db.add(project)
    db.flush()
    return project.id


def synthetic_research_stock(db, suffix):
    """One isolated identity, feature seed, weekday sessions and daily bars for plan_payload."""
    from datetime import date
    from sqlalchemy import text
    from src.models.tables import Instrument
    from src.services.columnar_market_data_loader import FEATURE_FIELDS

    stock = Instrument(
        share_class_figi=suffix, ticker_canonical="Q" + suffix[:10].upper(),
        asset_type="CS", currency="USD", exchange="XNYS", listed_at=date(2020, 1, 1),
    )
    db.add(stock)
    db.flush()
    weekdays = "FROM generate_series('2023-12-01'::timestamp,'2024-12-31',interval '1 day') d WHERE extract(isodow FROM d)<6"
    db.execute(text(f'''
        INSERT INTO eod_bars(instrument_id,ts_utc,open_u,high_u,low_u,close_u,
                             open_fa,high_fa,low_fa,close_fa,fwd_factor,bwd_factor,volume)
        SELECT :id,(d+interval '21 hours') AT TIME ZONE 'UTC',100,105,95,100,100,105,95,100,1,1,1000000
        {weekdays}
    '''), {"id": stock.id})
    overrides = {
        "zscore_20": "CASE WHEN extract(day FROM d)::int%10<3 THEN -3 ELSE 0 END",
        "adv_20": "1000000", "atr_14": "1", "rsi_14": "20",
    }
    columns = ",".join(f'"{field}"' for field in FEATURE_FIELDS)
    values = ",".join(overrides.get(field, "100") for field in FEATURE_FIELDS)
    db.execute(text(f'''
        INSERT INTO daily_features(instrument_id,dt_ny,{columns})
        SELECT :id,d::date,{values} {weekdays}
    '''), {"id": stock.id})
    db.execute(text('''
        INSERT INTO signal_market_sessions(market,session_date,is_open,source,fetched_at)
        SELECT 'US', d::date, extract(isodow FROM d)<6, 'synthetic-stdio', now()
        FROM generate_series('2024-01-02'::timestamp, '2024-12-31', interval '1 day') d ON CONFLICT DO NOTHING
    '''))
    return stock
