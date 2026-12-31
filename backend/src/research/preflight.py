"""Read-only plan readiness, shared by review, approval and dispatch.

Sealed windows expose coverage counts only. Development fingerprints cover the
exact observation/feature inputs, identities and reviewed corporate actions.
"""
from datetime import UTC, date, datetime, timedelta
from sqlalchemy import select, text
from src.models.tables import Instrument, MarketDataMaintenanceState, SignalMarketSession
from src.services.backtest_benchmark_service import BenchmarkDataError, load_benchmark_input
from src.services.corporate_action_service import inspect_forward_adjusted_actions
from src.services.columnar_market_data_loader import FEATURE_RANGE_SQL
from src.services.strategy_registry import required_feature_keys, strategy_data_requirements


def execution_protocol(objectives):
    return {'candidate_selection': 'pareto_rank_then_params_hash',
        'objectives': objectives, 'metric_basis': 'saved_completion_metrics'}


def require_ready(preflight):
    from src.research.service import ResearchError
    if preflight['status'] == 'blocked':
        blocked = [item for item in preflight['checks'] if item['status'] == 'blocked']
        raise ResearchError('research_preflight_blocked', '; '.join(item['message'] for item in blocked)[:2000])


def check_plan(db, draft, snapshot, *, holdout=False, allow_draining=False):
    from src.research.service import canonical_hash, freeze_universe, guard_window, json_value
    from src.services.market_data_maintenance_service import MARKET_DATA_ADVISORY_LOCK_KEY
    # The normal read-lock helper creates a missing maintenance row. A preview is
    # strictly read-only, so take the same shared transaction lock directly.
    db.execute(text('SELECT pg_advisory_xact_lock_shared(:key)'), {'key': MARKET_DATA_ADVISORY_LOCK_KEY})
    universe = freeze_universe(db, draft, snapshot['universe'])
    ids = universe['instrumentIds']
    checks = []

    def check(code, blocked, message, details=None, *, warning=False):
        checks.append(dict(code=code, status='blocked' if blocked else 'warn' if warning else 'ready',
            message=message, details=json_value(details or {})))

    state = db.scalar(select(MarketDataMaintenanceState).where(MarketDataMaintenanceState.id == 1)
        .execution_options(populate_existing=True))
    maintenance = state.status if state else 'ready'
    check('maintenance', maintenance != 'ready' and not (allow_draining and maintenance == 'draining'),
        f'Market data maintenance: {maintenance}',
        {'required_scope': 'forward_only', 'validation_scope': state.validation_scope if state else None})
    if state and state.validation_scope == 'forward_only':
        check('validation_scope', False, 'Forward-adjusted research is available; full forward/backward validation is not certified',
            {'validation_scope': state.validation_scope, 'selected_status': state.quality_report.get('status'),
             'global_full_status': (state.quality_report.get('global_full') or {}).get('status')}, warning=True)
    windows = ([draft.sealed_holdout] if holdout else [draft.in_sample, draft.out_of_sample])
    start, end = min(window.start_date for window in windows), max(window.end_date for window in windows)
    strategy = snapshot['strategy']
    if draft.runtime_artifact_id:
        from src.research.artifact_runtime import artifact_catalog
        catalog = artifact_catalog(db, draft.runtime_artifact_id)
        history = catalog['history_length']
    else:
        history = strategy_data_requirements(draft.strategy_type).history_length
    baseline = snapshot.get('baseline')
    if baseline:
        history = max(history, strategy_data_requirements(baseline['strategy_type']).history_length)
    warmup_days = 400 if draft.universe_policy or history else 0
    coverage_start = start - timedelta(days=warmup_days)
    guard_window(db, coverage_start, end)
    # Parameters are validated before this service; include every permitted scalar
    # value so a later candidate cannot introduce an unexamined feature dependency.
    params = [strategy['params']]
    from src.services.adaptive_research_service import _apply_scalar_overrides
    params.extend(_apply_scalar_overrides(strategy['params'], {path: value})
        for path, values in draft.parameter_space.items() for value in values)
    params.extend(_apply_scalar_overrides(strategy['params'], item.overrides) for item in draft.initial_candidates)
    features = set(catalog['required_features']) if draft.runtime_artifact_id else {
        key for values in params for key in required_feature_keys(draft.strategy_type, values)}
    if baseline:
        features.update(required_feature_keys(baseline['strategy_type'], baseline['params']))
    features = sorted(features)
    members = list(db.scalars(select(Instrument).where(Instrument.id.in_(ids))))
    exchanges = {"US": ("USD", {"XNAS", "XNYS", "XASE"}), "CN": ("CNY", {"XSHG", "XSHE", "XBSE"})}
    market = next((code for code, (currency, venues) in exchanges.items()
        if members and len(members) == len(set(ids))
        and all(item.currency == currency and item.exchange in venues for item in members)
        and (not draft.universe_policy or set(draft.universe_policy.exchanges) <= venues)), None)
    check("market_scope", market is None, f"{market} daily equity" if market else
        "Use one market: USD XNAS/XNYS/XASE or CNY XSHG/XSHE/XBSE", {"market": market})

    def check_reference(key, identity):
        item = db.get(Instrument, identity)
        venues = exchanges[market][1] if market else set()
        if market == "US":
            venues = venues | {"ARCX"}  # NYSE Arca benchmarks, e.g. SPY
        mismatch = not market or not item or item.currency != exchanges[market][0] or item.exchange not in venues
        check(key, mismatch, "Benchmark or market filter is outside the selected market" if mismatch
              else f"{market} reference confirmed")

    sessions = list(db.scalars(select(SignalMarketSession.session_date).where(
        SignalMarketSession.market == market, SignalMarketSession.is_open.is_(True),
        SignalMarketSession.session_date.between(start, end)).order_by(SignalMarketSession.session_date)))
    # Use the official calendar, not a guessed weekday schedule or observed bars.
    expected = [day for day in sessions if any(w.start_date <= day <= w.end_date for w in windows)]
    calendar_days = db.scalar(select(text('count(*)')).select_from(SignalMarketSession).where(
        SignalMarketSession.market == market, SignalMarketSession.session_date.between(start, end)))
    calendar_complete = calendar_days == (end - start).days + 1 and bool(expected)
    check('calendar', not calendar_complete, 'Official calendar coverage is complete' if calendar_complete
        else 'Official calendar has missing dates; refresh it before approval',
        {'calendar_days': calendar_days, 'expected_calendar_days': (end-start).days+1, 'open_sessions': len(expected)})
    if draft.batch_search:
        from src.research.signal_execution import _calendar
        try:
            calendar = _calendar(db, market, coverage_start, end)
            check("batch_calendar", False, "Warmup and evaluation calendar verified")
        except ValueError as exc:
            calendar = None
            check("batch_calendar", True, str(exc))
    else:
        calendar = None
    event_context = None
    if draft.event_risk:
        from src.event_risk.service import EventRiskError
        from src.services.event_risk_execution import freeze_event_risk_context
        try:
            event_context = freeze_event_risk_context(db, ids, start, end, draft.event_risk, market=market)
            coverage = event_context['snapshot']['coverage']
            check('event_risk', False, 'Reviewed historical event coverage and execution policy frozen',
                {'sha256': event_context['sha256'], 'coverage': {key: coverage[key]
                    for key in ('qualified', 'counts', 'total_instruments')},
                 'policy': event_context['policy']})
        except (EventRiskError, ValueError) as exc:
            check('event_risk', True, str(exc), {'error_code': getattr(exc, 'code', 'event_risk_not_ready')})
    benchmark = None
    auxiliary_inputs = {}
    action_ids = set(ids)
    if draft.benchmark_symbol:
        try:
            benchmark = load_benchmark_input(db, draft.benchmark_symbol, start, end,
                windows=[(w.start_date, w.end_date) for w in windows], expected_dates=expected)
            check_reference('benchmark_market', benchmark['instrument_id'])
            if draft.batch_search and draft.batch_search.mode == "gpu" and not holdout:
                opens = db.execute(text("""SELECT dt_ny,COALESCE(open_fa,open_u)
                    FROM eod_bars WHERE instrument_id=:identity AND dt_ny BETWEEN :first AND :last
                    ORDER BY dt_ny"""), dict(identity=benchmark["instrument_id"],
                    first=draft.in_sample.start_date, last=draft.in_sample.end_date)).all()
                if market == "US" and draft.batch_search.top_k >= 4 and draft.batch_search.rerank_factor > 1:
                    from src.research.parameter_ranker import regime
                    benchmark["ranking_regime"] = regime(benchmark["closes"], draft.in_sample.end_date)
                benchmark["training_opens_hash"] = canonical_hash([(str(d),v) for d,v in opens])
            action_ids.add(benchmark['instrument_id'])
            check('benchmark', False, 'Independent benchmark coverage and adjusted prices verified',
                {key: value for key, value in benchmark.items() if key != 'closes'})
        except BenchmarkDataError as exc:
            check('benchmark', True, str(exc), {'error_code': exc.code})
    from src.research.artifact_dataset import support_market_symbols
    from src.services.support_resistance_risk_service import load_support_risk_context
    symbols = support_market_symbols({'strategyType': draft.strategy_type, 'baseParams': strategy['params'],
        'baseline': baseline}, {'parameter_space': draft.parameter_space}, params)
    for symbol in symbols:
        auxiliary_start = coverage_start - timedelta(days=600)
        guard_window(db, auxiliary_start, end)
        try:
            inputs = load_benchmark_input(db, symbol, auxiliary_start, end)
            check_reference('filter_market:' + symbol, inputs['instrument_id'])
            action_ids.add(inputs['instrument_id'])
            context = load_support_risk_context(db, {'market_filter_enabled': True, 'market_filter_symbol': symbol}, coverage_start, end)
            missing = sorted(day for day in expected if str(day.toordinal()) not in context['market'])
            auxiliary_inputs[symbol] = {'inputs': inputs, 'context': context}
            check('market_filter:' + symbol, bool(missing), f'{symbol}: {len(missing)} market-filter sessions lack a 200-close context',
                {'missing_sessions': missing[:20], 'source_date_range': [auxiliary_start, end]})
        except ValueError as exc:
            check('market_filter:' + symbol, True, str(exc))
    from src.services.merger_settlement_service import load_merger_settlements
    try:
        mergers = load_merger_settlements(db, ids, start, end)
    except ValueError as exc:
        mergers = []
        check('merger_settlements', True, str(exc))
    actions = inspect_forward_adjusted_actions(db, sorted(action_ids), position_instrument_ids=ids,
        position_start=coverage_start, position_end=end, flat_start=True)
    check('corporate_actions', bool(actions['issues']) or not actions['schema_ready'],
        f"Corporate actions: {len(actions['issues'])} unresolved or invalid groups",
        {'source_count': actions['source_count'], 'issue_count': len(actions['issues']),
         'issues': actions['issues'][:20], 'schema_ready': actions['schema_ready'],
         'excluded_non_dependency_count': len(actions['excluded_non_dependency']),
         'excluded_non_dependency': actions['excluded_non_dependency'][:20],
         'dependency_basis': 'All stored FA history and derived features, plus position events in the frozen input window; no global BA clearance'})
    connection = db.connection().connection.driver_connection
    arguments = dict(instrument_ids=ids, start_date=coverage_start, end_date=end)
    # Feature identifiers are native catalog constants, never user-provided SQL.
    invalid_features = ' OR '.join(f'"{key}" IN (\'NaN\'::float8, \'Infinity\'::float8, \'-Infinity\'::float8)' for key in features) or 'FALSE'
    policy = draft.universe_policy
    eligible = ('close_unadjusted >= %(min_price)s AND dollar_volume_20 >= %(min_volume)s AND history_sessions >= %(min_history)s'
        if policy else 'TRUE')
    arguments.update(min_price=policy.min_unadjusted_close if policy else 0,
        min_volume=policy.min_dollar_volume_20 if policy else 0, requested_start=start,
        min_history=policy.min_history_sessions if policy else history)
    with connection.cursor() as cursor:
        cursor.execute("""SELECT count(*), count(distinct instrument_id), max(dt_ny),
            count(*) FILTER (WHERE open_fa IS NULL OR high_fa IS NULL OR low_fa IS NULL OR close_fa IS NULL
                OR least(open_fa,high_fa,low_fa,close_fa) <= 0
                OR greatest(open_fa,high_fa,low_fa,close_fa)::text IN ('NaN','Infinity')
                OR low_fa > least(open_fa, close_fa) OR high_fa < greatest(open_fa, close_fa)
                OR close_u IS NULL OR close_u <= 0 OR close_u::text IN ('NaN','Infinity')
                OR fwd_factor IS NULL OR fwd_factor <= 0 OR fwd_factor::text IN ('NaN','Infinity'))
            FROM eod_bars WHERE instrument_id=ANY(%(instrument_ids)s)
            AND dt_ny BETWEEN %(start_date)s AND %(end_date)s""", arguments)
        bar_count, instrument_count, latest_observed, invalid_prices = cursor.fetchone()
        cursor.execute("""SELECT count(*) FILTER (WHERE f.instrument_id IS NULL),
            count(*) FILTER (WHERE f.asof < b.asof) FROM eod_bars b LEFT JOIN daily_features f
            USING(instrument_id,dt_ny) WHERE b.instrument_id=ANY(%(instrument_ids)s)
            AND b.dt_ny BETWEEN %(start_date)s AND %(end_date)s""", arguments)
        missing_features, stale_features = cursor.fetchone()
        cursor.execute("""SELECT count(*) FROM daily_feature_states
            WHERE instrument_id=ANY(%(instrument_ids)s) AND dirty""", arguments)
        dirty_states, = cursor.fetchone()
        check("feature_state", bool(dirty_states), f"{dirty_states} feature histories require repair")
        cursor.execute('SELECT count(*), count(*) FILTER (WHERE '+invalid_features+'), '
            'count(*) FILTER (WHERE ('+invalid_features+') AND '+eligible+
            ' AND dt_ordinal >= (%(requested_start)s::date - DATE \'0001-01-01\' + 1)) FROM ('+
            'SELECT p.*, row_number() OVER (PARTITION BY instrument_id ORDER BY dt_ordinal) AS history_sessions FROM ('+
            FEATURE_RANGE_SQL.replace('(f.dt_ny - DATE \'0001-01-01\' + 1)::bigint',
                '(f.dt_ny - DATE \'0001-01-01\' + 1)::bigint AS dt_ordinal')+
            ") p JOIN instruments i ON i.id=p.instrument_id WHERE i.listed_at IS NULL "
            "OR p.dt_ordinal >= (i.listed_at - DATE '0001-01-01' + 1)) prepared", arguments)
        prepared_count, unavailable_features, eligible_unavailable = cursor.fetchone()
        cursor.execute("""SELECT count(*), max(f.dt_ny) FROM daily_features f JOIN eod_bars b
            USING(instrument_id,dt_ny) WHERE f.instrument_id=ANY(%(instrument_ids)s)
            AND f.dt_ny BETWEEN %(start_date)s AND %(end_date)s""", arguments)
        _, latest_feature = cursor.fetchone()
        cursor.execute('SELECT DISTINCT dt_ny FROM eod_bars WHERE instrument_id=ANY(%s) AND dt_ny BETWEEN %s AND %s', (ids, start, end))
        observed_dates = {row[0] for row in cursor.fetchall()}
        # Aggregate row hashes per instrument to keep intermediate strings bounded.
        # Include all columns so a vendor or feature revision cannot silently reuse approval.
        fingerprints = []
        for table in ('eod_bars', 'daily_features'):
            cursor.execute(f"""SELECT instrument_id, md5(string_agg(md5(row_to_json(t)::text), '' ORDER BY dt_ny))
                FROM {table} t WHERE instrument_id=ANY(%(instrument_ids)s)
                AND dt_ny BETWEEN %(start_date)s AND %(end_date)s GROUP BY instrument_id ORDER BY instrument_id""", arguments)
            fingerprints.append([table, cursor.fetchall()])
        # FEATURE_RANGE_SQL uses exactly one previous feature row for its LAGs.
        cursor.execute("""SELECT ids.id, seed.dt_ny, md5(row_to_json(seed)::text), coalesce(seed.asof < bars.asof, FALSE)
            FROM unnest(%(instrument_ids)s::bigint[]) AS ids(id) LEFT JOIN LATERAL (
                SELECT * FROM daily_features WHERE instrument_id=ids.id AND dt_ny < %(start_date)s
                ORDER BY dt_ny DESC LIMIT 1) seed ON TRUE
            LEFT JOIN eod_bars bars ON bars.instrument_id=seed.instrument_id AND bars.dt_ny=seed.dt_ny
            ORDER BY ids.id""", arguments)
        seeds = cursor.fetchall()
        stale_seed_features = sum(row[3] for row in seeds)
        fingerprints.append(['previous_feature_seed', seeds])
        cursor.execute("""SELECT id, ticker_canonical, asset_type, exchange, currency, listed_at, delisted_at
            FROM instruments WHERE id=ANY(%s) ORDER BY id""", (ids,))
        identities = cursor.fetchall()
        cursor.execute("""SELECT id, instrument_id, symbol, valid_from, valid_to, is_primary FROM symbol_history
            WHERE instrument_id=ANY(%s) AND valid_from <= %s AND (valid_to IS NULL OR valid_to >= %s)
            ORDER BY instrument_id, valid_from, id""", (ids, end, coverage_start))
        identities += cursor.fetchall()
        numeric_ok = True
        if draft.strategy_type == 'support_resistance':
            cursor.execute("""SELECT count(*) FROM information_schema.columns
                WHERE table_schema=current_schema() AND data_type='numeric' AND numeric_precision IS NULL
                AND ((table_name='support_resistance_zone_versions' AND column_name IN
                    ('center_price','lower_price','upper_price','atr_width','slope_per_session','end_center_price','end_lower_price','end_upper_price'))
                 OR (table_name IN ('support_resistance_run_events','support_resistance_materialization_events')
                    AND column_name IN ('lower_price','upper_price')))""")
            numeric_ok = cursor.fetchone()[0] == 12
    check('adjusted_prices', bool(invalid_prices), f'{invalid_prices} invalid or missing adjusted OHLC observations',
        {'observation_count': bar_count, 'instrument_count': instrument_count, 'requested_instrument_count': len(ids),
         'invalid_price_rows': invalid_prices})
    missing_sessions = sorted(set(expected) - observed_dates)
    check('market_sessions', bool(missing_sessions), f'{len(missing_sessions)} open sessions without any universe observations',
        {'missing_session_count': len(missing_sessions), 'first_missing_dates': missing_sessions[:20]})
    check('features', bool(missing_features or stale_features or stale_seed_features or eligible_unavailable or not prepared_count),
        f'{missing_features} absent and {stale_features} stale feature rows; {stale_seed_features} stale prior seeds; '
        f'{eligible_unavailable} unavailable required feature observations in eligible research rows',
        {'prepared_observations': prepared_count, 'missing_feature_rows': missing_features,
         'stale_feature_rows': stale_features,
         'stale_previous_seed_rows': stale_seed_features,
         'unavailable_feature_rows': unavailable_features, 'eligible_unavailable_feature_rows': eligible_unavailable,
         'required_features': features, 'warmup_days': warmup_days,
         'count_semantics': 'Row counts overlap with invalid-price counts; do not sum. Warmup or price/liquidity-ineligible null feature rows remain visible.'})
    check('numeric_contract', not numeric_ok, 'SR numeric storage contract v3' if numeric_ok
        else 'SR price columns require the NUMERIC storage rollout before approval')
    # Never freeze or expose holdout prices during development review.
    if draft.sealed_holdout and not holdout:
        check('sealed_holdout', False, 'Holdout remains sealed; actual input is frozen only after candidate selection',
            {'start_date': draft.sealed_holdout.start_date, 'end_date': draft.sealed_holdout.end_date})
    blocked = any(item['status'] == 'blocked' for item in checks)
    result = dict(market=market, status='blocked' if blocked else 'warn' if any(item['status']=='warn' for item in checks) else 'ready',
        checked_at=datetime.now(UTC).isoformat(), checks=checks,
        latest_observed_date=latest_observed.isoformat() if latest_observed else None,
        latest_research_ready_date=min(latest_observed, latest_feature).isoformat()
            if not blocked and latest_observed and latest_feature else None,
        scope_fingerprint=canonical_hash(json_value({'universe': universe, 'identities': identities,
            'windows': [(w.start_date, w.end_date) for w in windows], 'coverage_start': coverage_start, 'features': features,
            'data': fingerprints, 'merger_settlements': mergers, 'actions': actions['actions'], 'action_reviews': actions['groups'],
            'action_sources': actions['source_fingerprint'], 'excluded_actions': actions['excluded_non_dependency'],
            'benchmark': benchmark, 'auxiliary_inputs': auxiliary_inputs,
            'numeric_contract': numeric_ok, 'calendar': sessions, 'batch_calendar': calendar,
            **({'event_risk_sha256': event_context['sha256']} if event_context else {})})))
    if event_context:
        result['event_risk_context'] = event_context
    return result
