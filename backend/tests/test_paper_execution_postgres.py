"""Opt-in PostgreSQL lock, uniqueness and cascade protection on a dedicated local DB."""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
from datetime import datetime, timezone
from sqlalchemy import create_engine, text, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError, DBAPIError
from src.models.tables import Base, PaperTradingAccount, Strategy, StrategyRun, Signal
from src.services.paper_execution_service import account_lock

URL=os.environ.get('PAPER_TEST_DATABASE_URL','')

@unittest.skipUnless(URL,'set PAPER_TEST_DATABASE_URL for isolated PostgreSQL execution tests')
class PaperPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url=make_url(URL)
        if url.host not in {'localhost','127.0.0.1'} or url.database != 'quant_paper_execution_test':
            raise RuntimeError('Only the dedicated local quant_paper_execution_test database is permitted')
        cls.engine=create_engine(URL)
        names=['instruments','paper_trading_accounts','strategy_portfolios','strategies','strategy_allocations',
               'strategy_runs','signals','transactions','portfolio_snapshots']
        Base.metadata.create_all(cls.engine,tables=[Base.metadata.tables[n] for n in names])
        with cls.engine.begin() as c:
            c.execute(text((Path(__file__).parents[1]/'utils/create_zzzzzzzz_paper_execution.sql').read_text()))

    @classmethod
    def tearDownClass(cls): cls.engine.dispose()

    def setUp(self):
        self.key=uuid4().hex
        with Session(self.engine,expire_on_commit=False) as db:
            a=PaperTradingAccount(name=self.key,broker_account_id=self.key,api_key_env='NONE',secret_key_env='NONE')
            s=Strategy(strategy_key=self.key,name=self.key,strategy_type='trend',version=1,params={})
            db.add_all([a,s]);db.flush()
            r=StrategyRun(strategy_id=s.id,strategy_version=1,mode='paper',config_snapshot={})
            db.add(r);db.flush()
            sig=Signal(strategy_id=s.id,run_id=r.id,ts=datetime.now(timezone.utc),symbol='AAPL',signal='BUY',
                paper_account_id=a.id,paper_client_order_id=self.key,features={'paper_execution':{'status':'submitting'}})
            db.add(sig);db.commit()
            self.account_id,self.strategy_id,self.run_id,self.signal_id=a.id,s.id,r.id,sig.id

    def tearDown(self):
        with self.engine.begin() as c:
            c.execute(text("UPDATE signals SET features='{}',paper_account_id=NULL WHERE id=:id"),{'id':self.signal_id})
            c.execute(text('DELETE FROM signals WHERE id=:id'),{'id':self.signal_id})
            c.execute(text('DELETE FROM strategy_runs WHERE id=:id'),{'id':self.run_id})
            c.execute(text('DELETE FROM strategies WHERE id=:id'),{'id':self.strategy_id})
            c.execute(text('DELETE FROM paper_trading_accounts WHERE id=:id'),{'id':self.account_id})

    def test_account_lock_survives_commit_and_releases_on_exit(self):
        def contender():
            with Session(self.engine) as db:
                try:
                    with account_lock(db,self.key):return 'acquired'
                except ValueError:return 'busy'
        with Session(self.engine) as db, ThreadPoolExecutor(max_workers=1) as pool:
            with account_lock(db,self.key):
                db.execute(text('SELECT 1'));db.commit()
                self.assertEqual(pool.submit(contender).result(),'busy')
            self.assertEqual(pool.submit(contender).result(),'acquired')

    def test_unique_intent_and_cascade_delete_protection(self):
        with Session(self.engine) as db:
            db.add(Signal(strategy_id=self.strategy_id,run_id=self.run_id,ts=datetime.now(timezone.utc),symbol='AAPL',signal='BUY',
                paper_account_id=self.account_id,paper_client_order_id=self.key))
            with self.assertRaises(IntegrityError):db.commit()
            db.rollback()
            with self.assertRaises(DBAPIError):
                db.execute(text('DELETE FROM strategy_runs WHERE id=:id'),{'id':self.run_id});db.commit()
            db.rollback()
            self.assertIsNotNone(db.get(Signal,self.signal_id))
