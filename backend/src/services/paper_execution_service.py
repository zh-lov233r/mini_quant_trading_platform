"""Durable Paper intents and account reconciliation. Reconciliation never mutates a broker."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone, date, timedelta, time
import hashlib
import logging
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from src.models.tables import (PaperTradingAccount, StrategyPortfolio, StrategyAllocation,
    Strategy, StrategyRun, Signal, Transaction, PortfolioSnapshot)
from src.services.alpaca_services import AlpacaClient, AlpacaClientError, AlpacaAPIError
from src.services.paper_account_service import (build_alpaca_client_for_account,
    build_broker_account_isolation_report, transaction_fill_applied)

logger = logging.getLogger(__name__)

NY = ZoneInfo('America/New_York')
TERMINAL = {'filled', 'canceled', 'cancelled', 'expired', 'rejected'}
INTENT_TERMINAL = {'filled', 'canceled', 'cancelled', 'expired', 'rejected', 'failed', 'skipped'}


def utcnow():
    return datetime.now(timezone.utc)


def execution(signal):
    return dict((signal.features or {}).get('paper_execution') or {})


def update_execution(signal, **changes):
    signal.features = {**(signal.features or {}), 'paper_execution': {**execution(signal), **changes}}


@contextmanager
def account_lock(db: Session, broker_account_id: str):
    """Session advisory lock on a dedicated connection survives service commits."""
    held = db.info.get('paper_account_lock')
    if held == broker_account_id:
        yield
        return
    if held is not None:
        raise ValueError('Cannot nest different Paper accounts')
    key = int.from_bytes(hashlib.sha256(('paper:' + broker_account_id).encode()).digest()[:8], 'big', signed=True)
    bind = db.get_bind()
    if bind.dialect.name != 'postgresql':
        # SQLite is used only by deterministic, single-session unit tests.
        db.info['paper_account_lock'] = broker_account_id
        try:
            yield
        finally:
            db.info.pop('paper_account_lock', None)
        return
    with bind.connect() as lock_connection:
        acquired = lock_connection.scalar(text('SELECT pg_try_advisory_lock(:key)'), {'key': key})
        if not acquired:
            raise ValueError('paper_account_busy: another account operation is in progress')
        db.info['paper_account_lock'] = broker_account_id
        try:
            yield
        finally:
            db.info.pop('paper_account_lock', None)
            lock_connection.execute(text('SELECT pg_advisory_unlock(:key)'), {'key': key})
            lock_connection.commit()


def bind_broker_identity(db, account, raw_account):
    identity = str(raw_account['id'])
    if account.mode != 'paper' or account.base_url.rstrip('/') != 'https://paper-api.alpaca.markets':
        raise ValueError('Paper execution requires the Alpaca paper endpoint')
    if account.broker_account_id and account.broker_account_id != identity:
        raise ValueError('paper_account_identity_changed: reconcile the original account before rebinding')
    other = db.scalar(select(PaperTradingAccount.id).where(
        PaperTradingAccount.broker_account_id == identity, PaperTradingAccount.id != account.id))
    if other:
        raise ValueError('This broker account is already bound to another local Paper account')
    account.broker_account_id = identity
    return identity


def account_transactions(db, account_id):
    names = select(StrategyPortfolio.name).where(StrategyPortfolio.paper_account_id == account_id)
    return list(db.scalars(select(Transaction).where(
        Transaction.meta['source'].as_string() == 'alpaca_paper',
        Transaction.meta['portfolio_name'].as_string().in_(names)).order_by(Transaction.ts, Transaction.id)))


def assert_paper_records_removable(db, *, account_id=None, portfolio_names=None, strategy_id=None):
    """Do not erase the evidence used to reconcile outstanding orders or exposure."""
    intents = select(Signal).where(Signal.paper_account_id.is_not(None))
    txns = select(Transaction).where(Transaction.meta['source'].as_string() == 'alpaca_paper')
    if account_id is not None:
        portfolio_names = set(db.scalars(select(StrategyPortfolio.name).where(StrategyPortfolio.paper_account_id == account_id)))
        intents = intents.where(Signal.paper_account_id == account_id)
    if strategy_id is not None:
        intents = intents.where(Signal.strategy_id == strategy_id)
        txns = txns.where(Transaction.strategy_id == strategy_id)
    if portfolio_names is not None:
        intents = intents.join(StrategyRun).where(StrategyRun.config_snapshot['paper_trading']['portfolio_name'].as_string().in_(portfolio_names))
        txns = txns.where(Transaction.meta['portfolio_name'].as_string().in_(portfolio_names))
    if any(execution(s).get('status') not in INTENT_TERMINAL for s in db.scalars(intents)):
        raise ValueError('paper_execution_protected: unresolved Paper intent; archive instead')
    net = {}
    for txn in db.scalars(txns):
        if (txn.meta or {}).get('broker_status') not in TERMINAL:
            raise ValueError('paper_execution_protected: unresolved broker order; archive instead')
        if transaction_fill_applied(txn):
            key = ((txn.meta or {}).get('portfolio_name'), txn.strategy_id, txn.symbol)
            net[key] = net.get(key, 0.0) + float(txn.qty) * (-1 if txn.side == 'SELL' else 1)
    if any(abs(qty) > 1e-6 for qty in net.values()):
        raise ValueError('paper_execution_protected: local exposure remains; reconcile before deletion')


def record_order(db, signal, order, account_id):
    from src.services import paper_trading_service as trading
    e = execution(signal)
    request = e['frozen_request']
    if not order.get('id') or not order.get('status'):
        raise ValueError('Broker order lacks its identity or status')
    if order.get('client_order_id') and order['client_order_id'] != signal.paper_client_order_id:
        raise ValueError('Broker client order ID does not match the frozen request')
    if e.get('order_id') and str(order['id']) != e['order_id']:
        raise ValueError('Broker order ID changed for a frozen request')
    txn = db.scalar(select(Transaction).where(Transaction.paper_account_id == account_id, Transaction.order_id == str(order['id'])))
    txn = trading._upsert_paper_broker_order_transaction(db, strategy_id=signal.strategy_id,
        run_id=signal.run_id, symbol=signal.symbol, side=signal.signal,
        trade_date=date.fromisoformat(e['eligible_trade_date']), reason=signal.reason or '', signal_ts=signal.ts,
        order=order, requested_qty=float(request['qty']), reference_price=float(e['reference_price']),
        client_order_id=signal.paper_client_order_id, portfolio_name=e['portfolio_name'],
        allocation_pct=float(e['allocation_pct']), existing_txn=txn,
        entry_signal_features=signal.features)
    txn.paper_account_id = account_id
    status = (txn.meta or {})['broker_status']
    if e.get('entry_channel') and transaction_fill_applied(txn):
        trading._record_channel_fill_violation_if_needed(db, signal=signal, execution_price=float(txn.price),
            projected_channel=trading.project_entry_channel(e['entry_channel'], sessions=1), transaction=txn)
    next_status = status if status in TERMINAL else 'cancel_requested' if e.get('status') == 'cancel_requested' else 'submitted'
    update_execution(signal, status=next_status,
        order_id=txn.order_id, broker_status=status, terminal=status in TERMINAL,
        filled_qty=(txn.meta or {}).get('filled_qty', 0), error=None)
    return txn


def refresh_run_execution(db, run_id):
    run = db.get(StrategyRun, run_id)
    intents = [s for s in db.scalars(select(Signal).where(Signal.run_id == run_id)) if s.paper_account_id]
    if not intents:
        txns = list(db.scalars(select(Transaction).where(Transaction.run_id == run_id)))
        pending = sum((t.meta or {}).get('broker_status') not in TERMINAL for t in txns if (t.meta or {}).get('source') == 'alpaca_paper')
        failed = int((run.summary_metrics or {}).get('failed_order_count') or 0)
        run.summary_metrics = {**(run.summary_metrics or {}),
            'execution_counts': {'submitted': pending, 'filled': sum((t.meta or {}).get('broker_status') == 'filled' for t in txns), 'failed': failed},
            'pending_order_count': pending,
            'execution_status': 'attention' if failed else 'pending' if pending else 'closed'}
        return
    states = [execution(s).get('status') for s in intents]
    counts = {name: states.count(name) for name in sorted(set(states))}
    pending = sum(s not in INTENT_TERMINAL for s in states)
    failed = sum(s in {'failed', 'rejected'} for s in states)
    needs_attention = failed or any(s in {'uncertain', 'blocked'} for s in states)
    status = ('attention' if needs_attention else 'waiting_open' if all(s == 'pending' for s in states)
              else 'pending' if pending else 'expired' if 'expired' in states else 'closed')
    run.summary_metrics = {**(run.summary_metrics or {}), 'execution_status': status,
        'pending_order_count': pending, 'failed_order_count': failed,
        'filled_order_count': states.count('filled'), 'expired_order_count': states.count('expired'),
        'submitted_order_count': sum(bool(execution(s).get('order_id')) for s in intents),
        'skipped_order_count': states.count('skipped'),
        'execution_counts': counts,
        'execution_errors': sorted({execution(s)['error'] for s in intents if execution(s).get('error')}),
        'paper_entry_executions': [execution(s) for s in intents]}


def reconcile_account(db, account_id, *, apply=False, client=None):
    """Preview rolls back all local changes; apply only persists verified broker observations."""
    account = db.get(PaperTradingAccount, UUID(str(account_id)))
    if account is None:
        raise ValueError('paper account not found')
    client = client or build_alpaca_client_for_account(account)
    try:
        raw_account = client.get_account()
        identity = str(raw_account['id'])
        with account_lock(db, identity):
            bind_broker_identity(db, account, raw_account)
            result = _reconcile_locked(db, account, client)
            result.update(status='ok', last_success_at=utcnow().isoformat(), error=None)
            if apply:
                account.reconciliation = result
                db.commit()
            else:
                db.rollback()
            return {**result, 'applied': apply}
    except (AlpacaClientError, ValueError) as exc:
        db.rollback()
        if apply and not str(exc).startswith('paper_account_busy'):
            account = db.get(PaperTradingAccount, UUID(str(account_id)))
            account.reconciliation = {**(account.reconciliation or {}), 'status': 'failed', 'error': str(exc), 'checked_at': utcnow().isoformat()}
            db.commit()
        raise


def _reconcile_locked(db, account, client):
    from src.services import paper_trading_service as trading
    changes = []
    touched_runs = set()
    for txn in account_transactions(db, account.id):
        if not trading._transaction_needs_broker_sync(txn):
            continue
        old = dict(txn.meta or {})
        order = client.get_order(txn.order_id)
        if str(order['id']) != txn.order_id:
            raise ValueError('Broker returned a different order ID')
        trading._upsert_paper_broker_order_transaction(db, strategy_id=txn.strategy_id,
            run_id=txn.run_id, symbol=txn.symbol, side=txn.side,
            trade_date=trading._transaction_trade_date(txn), reason=old.get('reason', ''),
            signal_ts=trading._parse_iso_datetime(old.get('signal_ts')), order=order,
            requested_qty=trading._requested_transaction_qty(txn), reference_price=float(old.get('reference_price') or 0),
            client_order_id=old.get('client_order_id'), portfolio_name=old['portfolio_name'],
            allocation_pct=float(old.get('allocation_pct') or 0), existing_txn=txn,
            entry_signal_features=old.get('entry_signal_features'))
        txn.paper_account_id = account.id
        if old != txn.meta:
            changes.append({'order_id': txn.order_id, 'symbol': txn.symbol, 'before': old.get('broker_status'),
                            'after': txn.meta['broker_status'], 'filled_qty': txn.meta['filled_qty']})
            touched_runs.add(txn.run_id)
            if txn.run_id:
                run = db.get(StrategyRun, txn.run_id)
                summary = dict(run.summary_metrics or {})
                summary['orders'] = [{**item, 'broker_status': txn.meta['broker_status'],
                    'filled_qty': txn.meta['filled_qty'], 'execution_price': float(txn.price) if transaction_fill_applied(txn) else None}
                    if item.get('order_id') == txn.order_id else item for item in summary.get('orders', [])]
                run.summary_metrics = summary
    db.flush()
    for signal in db.scalars(select(Signal).where(Signal.paper_account_id == account.id)):
        e = execution(signal)
        if e.get('status') in INTENT_TERMINAL:
            continue
        if e.get('frozen_request'):
            # Covers POST succeeded but no local transaction/order_id was committed.
            order = client.get_order_by_client_id(signal.paper_client_order_id)
            if order is not None:
                old = dict(e)
                record_order(db, signal, order, account.id)
                if old != execution(signal):
                    touched_runs.add(signal.run_id)
            elif e.get('order_id'):
                raise ValueError('Tracked broker order could not be located by client ID')
    db.flush()
    positions = client.list_positions()
    orders = client.list_orders(status='open', limit=500)
    if len(orders) >= 500:
        raise ValueError('Open order response may be truncated; new submissions are blocked')
    report = build_broker_account_isolation_report(db, account, raw_positions=positions, raw_orders=orders)
    if any(execution(s).get('frozen_request') and not execution(s).get('order_id')
           and execution(s).get('status') not in INTENT_TERMINAL
           for s in db.scalars(select(Signal).where(Signal.paper_account_id == account.id))):
        report['status'] = 'blocked'
        report['warnings'].append('A frozen submission awaits broker confirmation; new orders are blocked.')
    for run_id in touched_runs:
        if run_id:
            refresh_run_execution(db, run_id)
            _refresh_current_snapshot(db, run_id, positions)
    db.flush()
    unresolved = sum(execution(s).get('status') not in INTENT_TERMINAL for s in
        db.scalars(select(Signal).where(Signal.paper_account_id == account.id)))
    pending_orders = sum(trading._transaction_needs_broker_sync(t) for t in account_transactions(db, account.id))
    return {'checked_at': utcnow().isoformat(), 'changed_orders': changes,
            'pending_order_count': pending_orders, 'unresolved_intent_count': unresolved,
            'isolation_status': report['status'], 'warnings': report['warnings'],
            'position_differences': [{'symbol': p['symbol'], 'broker_qty': float(p.get('qty') or 0),
                'local_qty': p['local_qty'] or 0, 'qty_delta': p['qty_delta']}
                for p in report['positions'] if abs(p['qty_delta']) > 1e-6]}


def _refresh_current_snapshot(db, run_id, positions):
    from src.services import paper_trading_service as trading
    run = db.get(StrategyRun, run_id)
    cfg = (run.config_snapshot or {})['paper_trading']
    allocation = cfg.get('allocation') or {}
    capital = allocation.get('capital_base') or (run.summary_metrics or {}).get('capital_base')
    if capital is None:
        raise ValueError('Cannot rebuild Paper snapshot without the original capital base')
    config = trading.VirtualSubportfolioConfig(portfolio_name=cfg['portfolio_name'],
        capital_base=float(capital), allocation_pct=float(allocation.get('allocation_pct') or 0),
        allow_fractional=bool(allocation.get('allow_fractional', True)), source='reconciliation')
    prices = {p['symbol'].upper(): float(p['current_price']) for p in positions}
    sleeve = trading._rebuild_virtual_subportfolio_state(db, run.strategy_id, config, prices)
    db.add(PortfolioSnapshot(run_id=run.id, ts=utcnow(), cash=sleeve.cash, equity=sleeve.equity,
        gross_exposure=sleeve.gross_exposure, net_exposure=sleeve.net_exposure,
        positions=trading._serialize_virtual_positions(sleeve.positions_by_symbol, {}),
        metrics={'portfolio_name': cfg['portfolio_name'], 'paper_reconciled': True}))
    # Historical run equity and historical snapshot prices are not rewritten.
    run.summary_metrics = {**(run.summary_metrics or {}), 'ledger_cash': sleeve.cash,
        'ledger_equity': sleeve.equity, 'ledger_updated_at': utcnow().isoformat()}


def submit_intent(db, *, signal, client, request, reference_price, allocation_pct):
    """Persist the immutable request before POST, recover by exact client ID first."""
    e = execution(signal)
    if e.get('status') in INTENT_TERMINAL:
        raise ValueError('Paper intent is already terminal')
    account = db.get(PaperTradingAccount, signal.paper_account_id)
    identity = str(client.get_account()['id'])
    if identity != account.broker_account_id or e['broker_account_id'] != identity:
        raise ValueError('Paper broker identity changed')
    if db.info.get('paper_account_lock') != identity:
        raise ValueError('Paper submission requires the account execution lock')
    frozen = e.get('frozen_request')
    if frozen is not None:
        if float(frozen['qty']) > float(request['qty']) + 1e-9 or (request['side'] == 'buy' and
                (float(frozen.get('limit_price') or 0) > float(request.get('limit_price') or 0)
                 or float(frozen.get('limit_price') or 0) < reference_price)):
            update_execution(signal, status='blocked', error='Frozen request no longer meets current risk limits')
            db.commit()
            raise ValueError('Frozen request no longer meets current risk limits')
        request = frozen
    else:
        update_execution(signal, frozen_request=request, reference_price=reference_price,
            allocation_pct=allocation_pct, status='submitting')
        db.commit()
    posting = False
    try:
        order = client.get_order_by_client_id(signal.paper_client_order_id)
        if order is None:
            if frozen is not None:
                raise AlpacaClientError('Previously frozen submission is not yet located; confirmation required')
            posting = True
            order = client.submit_order(**request)
    except AlpacaClientError as exc:
        definite_rejection = (posting and isinstance(exc, AlpacaAPIError) and exc.status_code in {400, 401, 403, 422}
            and not any(word in str(exc).lower() for word in ('client', 'duplicate', 'unique')))
        update_execution(signal, status='rejected' if definite_rejection else 'uncertain', error=str(exc))
        db.commit()
        raise
    record_order(db, signal, order, account.id)
    db.commit()
    return order


def execution_eligibility(db, signal, account):
    e = execution(signal)
    portfolio = db.get(StrategyPortfolio, UUID(e['portfolio_id']))
    strategy = db.get(Strategy, signal.strategy_id)
    allocation = db.scalar(select(StrategyAllocation).where(StrategyAllocation.strategy_id == signal.strategy_id,
        StrategyAllocation.portfolio_name == e['portfolio_name']))
    if (account.status != 'active' or portfolio is None or portfolio.status != 'active'
            or portfolio.paper_account_id != account.id
            or strategy.status != 'active' or allocation is None or allocation.status != 'active'):
        return 'Paper account, portfolio, strategy and allocation must all be active'
    if e['trigger'] == 'scheduler' and not allocation.auto_run_enabled:
        return 'Automatic execution is disabled for this allocation'
    if e['broker_account_id'] != account.broker_account_id:
        return 'Paper broker identity changed'
    return None


def process_pending_orders(db, *, now=None, account_id=None):
    """One account at a time; synchronization is independent from new submissions."""
    now_ny = (now or utcnow()).astimezone(NY)
    stmt = select(PaperTradingAccount).order_by(PaperTradingAccount.id)
    if account_id is not None:
        stmt = stmt.where(PaperTradingAccount.id == account_id)
    processed = 0
    for account in list(db.scalars(stmt)):
        intents = list(db.scalars(select(Signal).where(Signal.paper_account_id == account.id)))
        intents = [s for s in intents if execution(s).get('status') not in INTENT_TERMINAL]
        if not intents:
            continue
        try:
            client = build_alpaca_client_for_account(account)
            identity = str(client.get_account()['id'])
            with account_lock(db, identity):
                report = reconcile_account(db, account.id, apply=True, client=client)
                intents.sort(key=lambda s: (s.signal != 'SELL', s.ts,
                    int((s.features or {}).get('strength', {}).get('rank') or 2**31 - 1),
                    -float((s.features or {}).get('strength', {}).get('score') or 0),
                    s.instrument_id or 2**63 - 1, s.symbol, str(s.id)))
                for signal in intents:
                    if execution(signal).get('status') in INTENT_TERMINAL:
                        continue
                    before = execution(signal)
                    try:
                        _dispatch_intent(db, account, signal, client, report, now_ny)
                    except (AlpacaClientError, ValueError) as exc:
                        db.rollback()
                        e = execution(signal)
                        update_execution(signal, status=e.get('status') if e.get('frozen_request') else 'blocked', error=str(exc))
                        logger.warning('Paper intent %s remains pending: %s', signal.id, exc)
                    if execution(signal).get('filled_qty', 0) > before.get('filled_qty', 0):
                        _refresh_current_snapshot(db, signal.run_id, client.list_positions())
                    refresh_run_execution(db, signal.run_id)
                    db.commit()
                    processed += 1
        except (AlpacaClientError, ValueError) as exc:
            db.rollback()
            logger.warning('Paper account %s processing deferred: %s', account.id, exc)
    return processed


def _dispatch_intent(db, account, signal, client, report, now_ny):
    from src.services import paper_trading_service as t
    e = execution(signal)
    eligible = date.fromisoformat(e['eligible_trade_date'])
    expired = now_ny.date() > eligible or (now_ny.date() == eligible and now_ny.time() >= t._paper_entry_cutoff())
    if e.get('order_id'):
        # Reconciliation already applied fills. Cancellation remains a broker action,
        # restricted to this explicitly authorized intent's SR entry policy.
        if e.get('entry_channel') and e.get('broker_status') not in TERMINAL:
            channel = t.project_entry_channel(e['entry_channel'], sessions=1)
            quote, _ = t._fresh_snapshot_ask(client.get_stock_snapshots([signal.symbol]).get(signal.symbol), expected_date=eligible, now=now_ny)
            inside = quote is not None and t.entry_price_is_inside_channel(channel, quote)[0]
            if (expired or not inside or e.get('channel_fill_violation')) and e.get('broker_status') != 'pending_cancel':
                update_execution(signal, status='cancel_requested')
                db.commit()
                client.cancel_order(e['order_id'])
        return
    if e.get('frozen_request'):
        # Even a 404 after a lost POST is not proof that the request was never accepted.
        update_execution(signal, status='uncertain', error='Frozen submission awaits broker confirmation; no automatic resubmission')
        return
    if expired:
        update_execution(signal, status='expired', error='Next-session opening window elapsed')
        return
    if now_ny.date() != eligible or now_ny.time() < time(9, 30):
        return
    reason = execution_eligibility(db, signal, account)
    if reason or report['isolation_status'] == 'blocked':
        update_execution(signal, status='blocked', error=reason or '; '.join(report['warnings']))
        return
    if any(execution(other).get('frozen_request') and not execution(other).get('order_id')
           and execution(other).get('status') not in INTENT_TERMINAL
           for other in db.scalars(select(Signal).where(Signal.paper_account_id == account.id))):
        update_execution(signal, status='blocked', error='Another frozen submission awaits broker confirmation')
        return
    if not client.get_clock()['is_open']:
        return
    orders = client.list_orders(status='open', limit=500)
    if len(orders) >= 500:
        raise ValueError('Open order response may be truncated; new submissions are blocked')
    # Do not interleave opposite fills in a cumulative per-order ledger.
    if any(o['symbol'].upper() == signal.symbol.upper() for o in orders):
        update_execution(signal, status='pending', error='Waiting for outstanding order on this symbol')
        return
    if signal.signal == 'BUY' and any(o['side'] == 'sell' for o in orders):
        update_execution(signal, status='pending', error='Waiting for sell confirmations')
        return
    snapshots = client.get_stock_snapshots([signal.symbol])
    price, stamp = t._fresh_snapshot_ask(snapshots.get(signal.symbol.upper()), expected_date=eligible, now=now_ny)
    if price is None:
        update_execution(signal, error='Waiting for a fresh opening quote')
        return
    strategy = db.get(Strategy, signal.strategy_id)
    run = db.get(StrategyRun, signal.run_id)
    runtime = {**t.build_runtime_payload(strategy), 'params': {k: v for k, v in run.config_snapshot.items() if k != 'paper_trading'}}
    raw_account = client.get_account()
    allocation = t._resolve_virtual_subportfolio_config(db, strategy.id, e['portfolio_name'], raw_account)
    # Keep the original capital base across this intent's evaluation and fill recovery.
    allocation.capital_base = float(run.config_snapshot['paper_trading']['allocation']['capital_base'])
    sleeve = t._rebuild_virtual_subportfolio_state(db, strategy.id, allocation, {signal.symbol: price})
    pending_buys = [o for o in orders if o['side'] == 'buy']
    if signal.signal == 'BUY' and any(not o.get('limit_price') for o in pending_buys):
        update_execution(signal, status='pending', error='Waiting for market buy confirmation before reserving more cash')
        return
    reserved_broker = sum(max(float(o['qty']) - float(o.get('filled_qty') or 0), 0) * float(o.get('limit_price') or price) for o in pending_buys)
    local_ids = {s.paper_client_order_id for s in db.scalars(select(Signal).where(Signal.strategy_id == strategy.id,
        Signal.paper_account_id == account.id)) if execution(s).get('portfolio_id') == e['portfolio_id']}
    pending_symbols = {o['symbol'].upper() for o in pending_buys if o.get('client_order_id') in local_ids}
    if signal.signal == 'BUY' and signal.symbol not in sleeve.positions_by_symbol and (
            sleeve.long_position_count + len(pending_symbols - set(sleeve.positions_by_symbol)) >= int(runtime['params']['risk']['max_positions'])):
        update_execution(signal, status='skipped', error='Position slots are reserved by pending buy orders')
        return
    reserved_sleeve = sum(max(float(o['qty']) - float(o.get('filled_qty') or 0), 0) * float(o.get('limit_price') or price)
        for o in pending_buys if o.get('client_order_id') in local_ids)
    sleeve.cash = max(sleeve.cash - reserved_sleeve, 0)
    cash = max(float(raw_account['cash']) - reserved_broker, 0)
    if signal.signal == 'SELL':
        positions = client.list_positions()
        broker_qty = next((float(p.get('qty_available', p['qty'])) for p in positions if p['symbol'].upper() == signal.symbol.upper()), 0)
        pos = sleeve.positions_by_symbol.get(signal.symbol.upper())
        if pos and pos.qty > broker_qty + 1e-6:
            update_execution(signal, status='blocked', error='Sell quantity exceeds broker available quantity')
            return
    asset = client.get_asset(signal.symbol)
    if not asset.get('tradable'):
        update_execution(signal, status='rejected', error='Asset is not tradable')
        return
    allocation.allow_fractional = allocation.allow_fractional and bool(asset.get('fractionable'))
    event = t.SignalEvent(strategy_id=str(strategy.id), ts=signal.ts, symbol=signal.symbol,
        instrument_id=signal.instrument_id, action=signal.signal, reason=signal.reason or '',
        score=float(signal.score) if signal.score is not None else None,
        metadata={**{k: v for k, v in signal.features.items() if k != 'paper_execution'},
                  'paper_client_order_id': signal.paper_client_order_id})
    if basis := event.metadata.get('opening_budget_basis'):
        from src.services.execution_profile_service import paper_opening_scale
        event.metadata['entry_budget_scale'] = paper_opening_scale(
            db, signal.instrument_id, date.fromisoformat(e['signal_trade_date']), eligible, basis, price)
    if e.get('entry_channel') and signal.signal == 'BUY':
        channel = t.project_entry_channel(e['entry_channel'], sessions=1)
        inside, reason = t.entry_price_is_inside_channel(channel, price)
        if not inside:
            update_execution(signal, status='skipped', error=reason)
            t._append_support_resistance_execution_event(db, signal, event_date=eligible,
                event_type='entry_channel_rejection', reason_code=reason, projected_channel=channel, execution_price=price)
            return
        if signal.symbol in sleeve.positions_by_symbol or sleeve.long_position_count >= int(runtime['params']['risk']['max_positions']):
            update_execution(signal, status='skipped', error='Position already present or position limit reached')
            return
        if not t.passes_strength_threshold(event):
            update_execution(signal, status='skipped', error='Signal strength below threshold')
            return
        sizing = t.native_support_resistance.size_entry(event.metadata['support_resistance'], price, sleeve.equity, min(cash, sleeve.cash), runtime['params']['risk'])
        limit = t._round_limit_price_down(min(float(channel['upper']), sizing['maximum_entry_price']))
        if sizing['quantity'] <= 0 or limit < price:
            update_execution(signal, status='skipped', error='Risk limit below quote or insufficient cash')
            return
        sizing = t.native_support_resistance.size_entry(event.metadata['support_resistance'], limit, sleeve.equity, min(cash, sleeve.cash), runtime['params']['risk'])
        qty = t._estimate_paper_buy_qty(sizing['quantity'] * limit, limit, allow_fractional=allocation.allow_fractional)
        if qty <= 0:
            update_execution(signal, status='skipped', error='No permissible quantity at the rounded limit')
            return
        outcome = t._submit_paper_order(db=db, strategy=strategy, run=run, trade_date=eligible, client=client,
            event=event, submit_orders=True, qty=qty, reference_price=price, client_order_id=signal.paper_client_order_id,
            portfolio_name=e['portfolio_name'], allocation_pct=allocation.allocation_pct, order_type='limit', limit_price=limit)
    else:
        outcomes, _, _ = t._execute_paper_orders(db=db, strategy=strategy, run=run, runtime=runtime,
            trade_date=eligible, client=client, broker_cash=cash, sleeve_state=sleeve,
            allocation_cfg=allocation, open_orders=orders, signals=[event], snapshots={signal.symbol: {'close': price}},
            submit_orders=True)
        outcome = outcomes[0]
    if outcome.status == 'skipped':
        update_execution(signal, status='skipped', error=outcome.reason)
