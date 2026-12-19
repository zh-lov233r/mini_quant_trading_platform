"""Broker-mocked recovery, account reconciliation and opening-window contracts."""
import unittest
from datetime import date, datetime, timezone
from uuid import uuid4
from unittest.mock import patch
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session

from src.models.tables import Base, PaperTradingAccount, StrategyPortfolio, StrategyAllocation, Strategy, StrategyRun, Signal, Transaction, PortfolioSnapshot
from src.services import paper_execution_service as service
from src.services import paper_trading_service as trading
from src.services.alpaca_services import AlpacaClientError, AlpacaAPIError
from src.services.strategy_registry import normalize_strategy_params, build_strategy_catalog


class Broker:
    def __init__(self):
        self.orders = {}
        self.submissions = []
        self.cancellations = []
        self.positions = []
        self.fail_after_accept = False
        self.offline = False

    def get_account(self):
        return {'id': 'broker-one', 'cash': '1000', 'equity': '1000'}

    def list_positions(self):
        return self.positions

    def list_orders(self, **kwargs):
        return [o for o in self.orders.values() if o['status'] not in service.TERMINAL]

    def get_order(self, order_id):
        if self.offline:
            raise AlpacaClientError('offline')
        return dict(next(o for o in self.orders.values() if o['id'] == order_id))

    def get_order_by_client_id(self, client_id):
        if self.offline:
            raise AlpacaClientError('offline')
        order = self.orders.get(client_id)
        return dict(order) if order else None

    def submit_order(self, **request):
        self.submissions.append(request)
        order = {'id': uuid4().hex, 'client_order_id': request['client_order_id'], 'symbol': request['symbol'],
            'side': request['side'], 'status': 'accepted', 'qty': str(request['qty']), 'filled_qty': '0',
            'filled_avg_price': None, 'limit_price': request.get('limit_price'), 'submitted_at': '2026-04-15T13:30:02Z'}
        self.orders[request['client_order_id']] = order
        if self.fail_after_accept:
            raise AlpacaClientError('timeout after broker acceptance')
        return order

    def cancel_order(self, order_id):
        self.cancellations.append(order_id)

    def get_clock(self):
        return {'is_open': True}

    def get_asset(self, symbol):
        return {'tradable': True, 'fractionable': True}

    def get_stock_snapshots(self, symbols):
        return {s: {'latestQuote': {'ap': 10, 't': '2026-04-15T13:30:01Z'}} for s in symbols}

    def fill(self, signal, qty, status='filled', at='2026-04-15T13:31:00Z'):
        self.orders[signal.paper_client_order_id].update(status=status, filled_qty=str(qty), filled_avg_price='10', updated_at=at, filled_at=at if status == 'filled' else None)
        self.positions = [{'symbol': signal.symbol, 'qty': str(qty), 'side': 'long', 'current_price': '10'}] if qty else []


class PaperExecutionTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite+pysqlite:///:memory:')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.broker = Broker()
        self.account = PaperTradingAccount(name='test', mode='paper', status='active', broker_account_id='broker-one',
            api_key_env='NO_KEY', secret_key_env='NO_SECRET', base_url='https://paper-api.alpaca.markets')
        self.db.add(self.account); self.db.flush()
        self.portfolio = StrategyPortfolio(name='test', status='active', paper_account_id=self.account.id)
        self.strategy = Strategy(strategy_key='test', name='test', strategy_type='trend', version=1,
            algorithm_revision=next(s['algorithm_revision'] for s in build_strategy_catalog() if s['strategy_type']=='trend'),
            status='active', params=normalize_strategy_params('trend', {'risk': {'position_size_pct': 0.1}, 'universe': {'symbols': ['AAPL']}}))
        self.db.add_all([self.portfolio, self.strategy]); self.db.flush()
        self.db.add(StrategyAllocation(strategy_id=self.strategy.id, portfolio_name='test', status='active', auto_run_enabled=True, allocation_pct=1, capital_base=1000))
        self.run = StrategyRun(strategy_id=self.strategy.id, strategy_version=1, mode='paper', status='completed',
            window_start=date(2026,4,14), window_end=date(2026,4,14),
            config_snapshot={**self.strategy.params, 'paper_trading': {'portfolio_name':'test','submit_orders': True,'trigger':'manual',
                'allocation': {'capital_base':1000,'allocation_pct':1,'allow_fractional':True}}}, summary_metrics={'capital_base':1000})
        self.db.add(self.run); self.db.commit()
        self.signal = self.intent('AAPL')
        self.patcher = patch('src.services.paper_execution_service.build_alpaca_client_for_account', return_value=self.broker)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)

    def intent(self, symbol, side='BUY'):
        signal = Signal(run_id=self.run.id,strategy_id=self.strategy.id,ts=datetime(2026,4,14,20,tzinfo=timezone.utc),
            symbol=symbol,signal=side,paper_account_id=self.account.id,paper_client_order_id='paper-'+uuid4().hex,
            features={'strength': {'score': 80, 'passes_threshold': True}, 'paper_execution':{'status':'pending','eligible_trade_date':'2026-04-15',
                'portfolio_name':'test','portfolio_id':str(self.portfolio.id),'broker_account_id':'broker-one','trigger':'manual'}})
        self.db.add(signal); self.db.commit()
        return signal

    def restart_session(self):
        identities = [(name, type(getattr(self, name)), getattr(self, name).id)
                      for name in ('account', 'portfolio', 'strategy', 'run', 'signal')]
        self.db.close()
        self.db = Session(self.engine, expire_on_commit=False)
        self.addCleanup(self.db.close)
        for name, model, identity in identities:
            setattr(self, name, self.db.get(model, identity))

    def submit(self, signal=None):
        signal=signal or self.signal
        with service.account_lock(self.db,'broker-one'):
            return service.submit_intent(self.db,signal=signal,client=self.broker,
                request={'symbol':signal.symbol,'side':signal.signal.lower(),'qty':5,'order_type':'limit','limit_price':10,
                    'time_in_force':'day','client_order_id':signal.paper_client_order_id,'extended_hours':False},
                reference_price=10,allocation_pct=1)

    def sync(self, apply=True):
        return service.reconcile_account(self.db,self.account.id,apply=apply,client=self.broker)

    def test_timeout_after_acceptance_recovers_without_a_second_post(self):
        self.broker.fail_after_accept=True
        with self.assertRaises(AlpacaClientError): self.submit()
        self.assertEqual(service.execution(self.signal)['status'],'uncertain')
        self.assertEqual(self.db.scalar(select(func.count()).select_from(Transaction)),0)
        self.restart_session()
        self.sync()
        self.assertEqual(service.execution(self.signal)['status'],'submitted')
        self.assertEqual(len(self.broker.submissions),1)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(Transaction)),1)

    def test_preview_partial_fill_cancel_and_duplicate_sync(self):
        self.submit(); self.broker.fill(self.signal,2,'partially_filled')
        preview=self.sync(False)
        self.assertEqual(len(preview['changed_orders']),1)
        self.assertEqual(self.db.scalar(select(Transaction)).meta['filled_qty'],0)
        self.sync()
        self.assertEqual(float(self.db.scalar(select(Transaction)).qty),2)
        self.broker.fill(self.signal,2,'canceled',at='2026-04-16T13:32:00Z')
        self.sync()
        n=self.db.scalar(select(func.count()).select_from(PortfolioSnapshot))
        self.sync()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(PortfolioSnapshot)),n)
        self.assertEqual(self.db.scalar(select(Transaction)).meta['execution_trade_date'],'2026-04-15')
        cfg=trading.VirtualSubportfolioConfig('test',1,1000,True,'test')
        sleeve=trading._rebuild_virtual_subportfolio_state(self.db,self.strategy.id,cfg,{'AAPL':10})
        self.assertEqual(sleeve.cash,980)
        self.assertEqual(sleeve.positions_by_symbol['AAPL'].qty,2)
        self.assertEqual(self.broker.cancellations,[])

    def test_old_response_cannot_undo_fill(self):
        self.submit(); self.broker.fill(self.signal,2,'partially_filled'); self.sync()
        self.broker.fill(self.signal,1,'partially_filled',at='2026-04-15T13:30:30Z')
        self.sync()
        self.assertEqual(float(self.db.scalar(select(Transaction)).qty),2)

    def test_broker_missing_local_position_and_offline_fail_closed(self):
        self.submit(); self.broker.fill(self.signal,5); self.sync()
        self.broker.positions=[]
        self.assertEqual(self.sync()['isolation_status'],'blocked')
        other=self.intent('MSFT'); self.broker.offline=True
        self.assertEqual(service.execution(other)['status'],'pending')
        # Add an uncertain request so an unavailable exact lookup cannot be treated as absent.
        self.broker.offline=False
        self.submit(other)
        self.broker.offline=True
        with self.assertRaises(AlpacaClientError): self.sync()
        self.assertEqual(self.account.reconciliation['status'],'failed')

    def test_open_dispatch_is_idempotent_and_expired_intent_does_not_submit(self):
        now=datetime(2026,4,15,13,30,5,tzinfo=timezone.utc)
        service.process_pending_orders(self.db,now=now)
        service.process_pending_orders(self.db,now=now)
        self.assertEqual(len(self.broker.submissions),1)
        second=self.intent('MSFT')
        service.process_pending_orders(self.db,now=datetime(2026,4,16,13,30,5,tzinfo=timezone.utc))
        self.assertEqual(service.execution(second)['status'],'expired')
        self.assertEqual(len(self.broker.submissions),1)

    def test_archived_portfolio_blocks_new_intent_but_still_syncs_existing(self):
        self.submit(); other=self.intent('MSFT')
        self.portfolio.status='archived'; self.db.commit()
        self.broker.fill(self.signal,5)
        service.process_pending_orders(self.db,now=datetime(2026,4,15,13,30,5,tzinfo=timezone.utc))
        self.assertEqual(service.execution(self.signal)['status'],'filled')
        self.assertEqual(service.execution(other)['status'],'blocked')
        self.assertEqual(len(self.broker.submissions),1)

    def test_unresolved_intent_and_open_exposure_cannot_be_erased(self):
        with self.assertRaisesRegex(ValueError,'protected'):
            service.assert_paper_records_removable(self.db,account_id=self.account.id)
        self.submit(); self.broker.fill(self.signal,5); self.sync()
        with self.assertRaisesRegex(ValueError,'exposure'):
            service.assert_paper_records_removable(self.db,strategy_id=self.strategy.id)

    def test_holiday_calendar_freezes_next_session_instead_of_wall_clock(self):
        event=trading.SignalEvent(strategy_id=str(self.strategy.id),ts=datetime(2026,7,2,20,tzinfo=timezone.utc),
            symbol='AAPL',action='SELL',reason='exit',metadata={})
        self.broker.get_calendar=lambda a,b:[{'date':'2026-07-02','close':'16:00'},{'date':'2026-07-06','close':'16:00'}]
        trading._prepare_paper_entries([event],strategy=self.strategy,portfolio_name='test',trade_date=date(2026,7,2),client=self.broker,submit_orders=True)
        self.assertEqual(event.metadata['paper_execution']['eligible_trade_date'],'2026-07-06')

    def test_cancel_request_remains_pending_until_broker_confirms(self):
        e=service.execution(self.signal); e['entry_channel']={'valid':True,'lower':9,'upper':11,'lower_slope_per_session':0,'upper_slope_per_session':0}
        self.signal.features={'paper_execution':e}; self.db.commit()
        self.submit()
        service.process_pending_orders(self.db,now=datetime(2026,4,15,13,36,tzinfo=timezone.utc))
        self.assertEqual(service.execution(self.signal)['status'],'cancel_requested')
        self.assertEqual(self.run.summary_metrics['pending_order_count'],1)
        self.broker.fill(self.signal,2,'canceled')
        self.sync()
        self.assertEqual(service.execution(self.signal)['status'],'canceled')
        self.assertEqual(self.run.summary_metrics['pending_order_count'],0)

    def round_trip(self, strategy_type):
        self.strategy.strategy_type=strategy_type
        self.strategy.algorithm_revision=next(s['algorithm_revision'] for s in build_strategy_catalog() if s['strategy_type']==strategy_type)
        self.strategy.params=normalize_strategy_params(strategy_type,{'risk':{'position_size_pct':0.1}})
        self.run.config_snapshot={**self.strategy.params,'paper_trading':self.run.config_snapshot['paper_trading']}
        if strategy_type=='support_resistance':
            e=service.execution(self.signal)
            e['entry_channel']={'valid':True,'lower':9,'upper':11,'lower_slope_per_session':0,'upper_slope_per_session':0}
            self.signal.features={**self.signal.features,'paper_execution':e,'support_resistance':{'stop_price':8,'target_price':30}}
        self.db.commit()
        service.process_pending_orders(self.db,now=datetime(2026,4,15,13,30,5,tzinfo=timezone.utc))
        self.assertEqual(len(self.broker.submissions),1)
        qty=self.broker.submissions[0]['qty']
        self.restart_session()
        self.broker.fill(self.signal,qty)
        self.sync()
        cfg=trading.VirtualSubportfolioConfig('test',1,1000,True,'test')
        sleeve=trading._rebuild_virtual_subportfolio_state(self.db,self.strategy.id,cfg,{'AAPL':10})
        self.assertAlmostEqual(sleeve.cash,1000-qty*10)
        sell=self.intent('AAPL','SELL')
        service.update_execution(sell,eligible_trade_date='2026-04-16')
        self.db.commit()
        self.broker.get_stock_snapshots=lambda symbols:{s:{'latestQuote':{'ap':10,'t':'2026-04-16T13:30:01Z'}} for s in symbols}
        service.process_pending_orders(self.db,now=datetime(2026,4,16,13,30,5,tzinfo=timezone.utc))
        self.assertEqual(len(self.broker.submissions),2)
        self.assertEqual(self.broker.submissions[1]['side'],'sell')
        self.broker.fill(sell,qty,at='2026-04-16T13:31:00Z');self.broker.positions=[]
        self.sync()
        sleeve=trading._rebuild_virtual_subportfolio_state(self.db,self.strategy.id,cfg,{'AAPL':10})
        self.assertAlmostEqual(sleeve.cash,1000)
        self.assertEqual(sleeve.long_position_count,0)
        self.assertEqual(self.run.summary_metrics['execution_status'],'closed')
        self.assertEqual(self.run.summary_metrics['execution_counts']['filled'],2)
        self.sync()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(Transaction)),2)

    def test_trend_buy_fill_sell_fill_round_trip(self):
        self.round_trip('trend')

    def test_sr_buy_fill_sell_fill_round_trip(self):
        self.round_trip('support_resistance')

    def test_pending_buy_reserves_cash_and_position_slots(self):
        self.strategy.params=normalize_strategy_params('trend',{'risk':{'position_size_pct':0.9,'max_positions':1}})
        self.run.config_snapshot={**self.strategy.params,'paper_trading':self.run.config_snapshot['paper_trading']}
        second=self.intent('MSFT')
        service.process_pending_orders(self.db,now=datetime(2026,4,15,13,30,5,tzinfo=timezone.utc))
        self.assertEqual(len(self.broker.submissions),1)
        self.assertEqual(service.execution(second)['status'],'skipped')
        self.assertIn('reserved',service.execution(second)['error'])

    def test_account_sync_covers_other_archived_portfolio(self):
        self.submit();self.broker.fill(self.signal,5)
        p=StrategyPortfolio(name='other',status='archived',paper_account_id=self.account.id)
        self.db.add(p);self.db.commit()
        second=self.intent('MSFT')
        service.update_execution(second,portfolio_name=p.name,portfolio_id=str(p.id))
        self.db.commit();self.submit(second)
        self.broker.fill(second,3,'partially_filled')
        self.broker.positions=[{'symbol':'AAPL','qty':'5','side':'long','current_price':'10'},
                              {'symbol':'MSFT','qty':'3','side':'long','current_price':'10'}]
        result=self.sync()
        self.assertEqual(len(result['changed_orders']),2)
        self.assertEqual(result['isolation_status'],'clean')
        self.assertEqual(self.broker.cancellations,[])

    def test_lost_post_with_no_lookup_result_stays_uncertain_and_blocks_new_cash(self):
        service.update_execution(self.signal, status='submitting', frozen_request={'qty':5}, reference_price=10, allocation_pct=1)
        self.db.commit()
        other=self.intent('MSFT')
        service.process_pending_orders(self.db,now=datetime(2026,4,15,13,30,5,tzinfo=timezone.utc))
        self.assertEqual(service.execution(self.signal)['status'],'uncertain')
        self.assertEqual(service.execution(other)['status'],'blocked')
        self.assertEqual(self.run.summary_metrics['failed_order_count'],0)
        self.assertEqual(self.run.summary_metrics['execution_status'],'attention')
        self.assertTrue(self.run.summary_metrics['execution_errors'])
        service.process_pending_orders(self.db,now=datetime(2026,4,16,13,30,5,tzinfo=timezone.utc))
        self.assertEqual(service.execution(self.signal)['status'],'uncertain')
        self.assertEqual(self.broker.submissions,[])

    def test_cancel_transport_failure_is_retried_until_confirmed(self):
        service.update_execution(self.signal,entry_channel={'valid':True,'lower':9,'upper':11,'lower_slope_per_session':0,'upper_slope_per_session':0})
        self.db.commit();self.submit()
        with patch.object(self.broker,'cancel_order',side_effect=AlpacaClientError('offline')):
            service.process_pending_orders(self.db,now=datetime(2026,4,15,13,36,tzinfo=timezone.utc))
        self.assertEqual(service.execution(self.signal)['status'],'cancel_requested')
        service.process_pending_orders(self.db,now=datetime(2026,4,15,13,37,tzinfo=timezone.utc))
        self.assertEqual(len(self.broker.cancellations),1)
        self.assertEqual(service.execution(self.signal)['status'],'cancel_requested')

    def test_actual_fill_requires_execution_time(self):
        self.submit();self.broker.fill(self.signal,5)
        order=self.broker.orders[self.signal.paper_client_order_id]
        order.pop('filled_at');order.pop('updated_at')
        with self.assertRaisesRegex(ValueError,'timestamp'): self.sync()
        self.assertEqual(self.db.scalar(select(Transaction)).meta['filled_qty'],0)

    def test_dry_run_does_not_consume_real_execution_eligibility(self):
        self.run.config_snapshot={**self.run.config_snapshot,'paper_trading':{**self.run.config_snapshot['paper_trading'],'submit_orders':False}}
        self.db.commit()
        with patch('src.services.paper_portfolio_activation_service.latest_ready_paper_trading_trade_date',return_value=date(2026,4,14)), \
             patch.object(trading,'_run_paper_trading',return_value='new-real-evaluation') as evaluate:
            result=trading.run_paper_trading(self.db,self.strategy.id,date(2026,4,14),submit_orders=True,portfolio_name='test',alpaca_client=self.broker)
        self.assertEqual(result,'new-real-evaluation')
        evaluate.assert_called_once()

    def test_sr_zero_quantity_at_final_limit_never_reaches_broker(self):
        self.strategy.strategy_type='support_resistance'
        self.strategy.algorithm_revision=next(s['algorithm_revision'] for s in build_strategy_catalog() if s['strategy_type']=='support_resistance')
        self.strategy.params=normalize_strategy_params('support_resistance',{})
        self.run.config_snapshot={**self.strategy.params,'paper_trading':self.run.config_snapshot['paper_trading']}
        service.update_execution(self.signal,entry_channel={'valid':True,'lower':9,'upper':11,'lower_slope_per_session':0,'upper_slope_per_session':0})
        self.signal.features={**self.signal.features,'support_resistance':{'stop_price':8,'target_price':30}}
        self.db.commit()
        with patch.object(trading.native_support_resistance,'size_entry',side_effect=[{'quantity':5,'maximum_entry_price':11},{'quantity':0,'maximum_entry_price':11}]):
            service.process_pending_orders(self.db,now=datetime(2026,4,15,13,30,5,tzinfo=timezone.utc))
        self.assertEqual(service.execution(self.signal)['status'],'skipped')
        self.assertEqual(self.broker.submissions,[])

    def test_only_native_selected_highest_stage_becomes_executable(self):
        events=[trading.SignalEvent(strategy_id=str(self.strategy.id),ts=datetime(2026,4,14,20,tzinfo=timezone.utc),
            symbol='AAPL',action='BUY',reason='stage',metadata={'strength':{'score':80},'setup':{'setup_id':'same','stage_index':stage}}) for stage in [1,3,2]]
        self.broker.get_calendar=lambda a,b:[{'date':'2026-04-14','close':'16:00'},{'date':'2026-04-15','close':'16:00'}]
        trading._prepare_paper_entries(events,strategy=self.strategy,portfolio_name='test',trade_date=date(2026,4,14),client=self.broker,submit_orders=True)
        self.assertEqual([e.metadata['paper_execution']['status'] for e in events],['skipped','pending','skipped'])

    def test_lookup_auth_failure_is_uncertain_not_a_rejected_order(self):
        with patch.object(self.broker,'get_order_by_client_id',side_effect=AlpacaAPIError('Unauthorized',status_code=401)):
            with self.assertRaises(AlpacaAPIError):self.submit()
        self.assertEqual(service.execution(self.signal)['status'],'uncertain')
        self.assertEqual(self.broker.submissions,[])
