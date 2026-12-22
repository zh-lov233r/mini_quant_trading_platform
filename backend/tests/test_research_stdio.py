"""Opt-in real STDIO -> approved trial -> native computation -> cited conclusion."""
import asyncio
import sys
import tempfile
import os
from pathlib import Path
from uuid import uuid4, UUID
from datetime import date
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from src.core.db import SessionLocal, engine
from src.models.tables import Instrument, StockBasket, Strategy, ResearchStep, ExperimentTrial, BacktestJob, StrategyRun, ResearchExperiment, AITask
from src.services.strategy_registry import build_strategy_catalog
from src.services.columnar_market_data_loader import FEATURE_FIELDS
from src.services import backtest_job_service as jobs
from src.research import service as s
from src.research.controller import tick
from src.mcp.server import TOOLS
from backend.tests.test_research_controller import plan_payload
from backend.tests.research_fixtures import create_project

ENABLED=os.getenv('RUN_RESEARCH_STDIO_TEST')=='1'
@skipUnless(ENABLED,'set RUN_RESEARCH_STDIO_TEST=1 and isolated DATABASE_URL')
class ResearchStdioTests(IsolatedAsyncioTestCase):
    async def test_native_round_and_evidence(self):
        url=make_url(str(engine.url))
        if url.host not in {'localhost','127.0.0.1'} or url.database!='quant_ai_research_test':
            raise RuntimeError('STDIO acceptance requires local quant_ai_research_test')
        suffix=uuid4().hex
        with SessionLocal() as db:
            project_id = create_project(db)
            stock=Instrument(share_class_figi=suffix,ticker_canonical='Q'+suffix[:10].upper(),exchange='XNYS',listed_at=date(2020,1,1))
            db.add(stock);db.flush()
            # Synthetic fixtures, no downloads or broker access. Every weekday has a complete row.
            db.execute(text('''INSERT INTO eod_bars(instrument_id,ts_utc,open_u,high_u,low_u,close_u,open_fa,high_fa,low_fa,close_fa,fwd_factor,bwd_factor,volume)
            SELECT :id,(d+interval '21 hours') AT TIME ZONE 'UTC',100,105,95,100,100,105,95,100,1,1,1000000
            FROM generate_series('2023-12-01'::timestamp,'2024-12-31',interval '1 day') d WHERE extract(isodow FROM d)<6'''),{'id':stock.id})
            cols=','.join('"'+x+'"' for x in FEATURE_FIELDS)
            values=','.join("CASE WHEN extract(day FROM d)::int%10<3 THEN -3 ELSE 0 END" if x=='zscore_20' else '1000000' if x=='adv_20' else '1' if x=='atr_14' else '20' if x=='rsi_14' else '100' for x in FEATURE_FIELDS)
            db.execute(text(f'''INSERT INTO daily_features(instrument_id,dt_ny,{cols}) SELECT :id,d::date,{values}
            FROM generate_series('2023-12-01'::timestamp,'2024-12-31',interval '1 day') d WHERE extract(isodow FROM d)<6'''),{'id':stock.id})
            db.execute(text("""INSERT INTO signal_market_sessions(market,session_date,is_open,source,fetched_at)
                SELECT 'US', d::date, extract(isodow FROM d)<6, 'synthetic-stdio', now()
                FROM generate_series('2024-01-02'::timestamp, '2024-12-31', interval '1 day') d ON CONFLICT DO NOTHING"""))
            basket=StockBasket(name='STDIO '+suffix[:8],symbols=[stock.ticker_canonical],status='active')
            strategy=Strategy(strategy_key=suffix,name='STDIO native acceptance',strategy_type='mean_reversion',params=next(x['defaults'] for x in build_strategy_catalog() if x['strategy_type']=='mean_reversion'),version=1,status='draft')
            strategy.algorithm_revision=next(x['algorithm_revision'] for x in build_strategy_catalog() if x['strategy_type']=='mean_reversion')
            db.add_all([basket,strategy]);db.commit();basket_id=basket.id;strategy_id=strategy.id
        env={**os.environ,'PYTHONPATH':os.pathsep.join([str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2]), os.environ.get('PYTHONPATH', '')]),'PAPER_TRADING_SCHEDULER_ENABLED':'false','PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS':'false'}
        params=StdioServerParameters(command=sys.executable,args=['-m','src.mcp.server'],env=env)
        async with stdio_client(params) as (read,write):
            async with ClientSession(read,write) as client:
                await client.initialize()
                names={t.name for t in (await client.list_tools()).tools}
                self.assertEqual(names,set(TOOLS));self.assertFalse(any('approve' in n or 'signal' in n or 'broker' in n for n in names))
                async def call(name,args):
                    result=await client.call_tool(name,args);self.assertFalse(result.isError,result.content);return result.structuredContent
                topic=await call('create_research_topic',{'project_id':project_id,'research_kind':'new_strategy','question':'Validate native results through MCP','idempotency_key':suffix})
                coverage=await call('check_data_coverage',{'basket_id':str(basket_id),'strategy_type':'mean_reversion','start_date':'2024-01-02','end_date':'2024-12-31'})
                self.assertEqual(coverage['readiness'],'observed_bars_complete')
                payload=plan_payload(basket_id,strategy_id);payload['search_policy']['maxRounds']=1
                await call('validate_research_plan',{'topic_id':topic['id'],'plan':payload})
                plan=await call('save_research_plan',{'topic_id':topic['id'],'plan':payload,'idempotency_key':suffix})
                with SessionLocal() as db:
                    self.assertIsNone(db.scalar(select(ResearchStep).where(ResearchStep.topic_id==topic['id'])))
                    s.approve_plan(db,topic['id'],plan['plan_id'],suffix);db.commit();tick(db);db.commit()
                    step=db.scalar(select(ResearchStep).where(ResearchStep.topic_id==topic['id']))
                    trials=list(db.scalars(select(ExperimentTrial).where(ExperimentTrial.experiment_id==step.experiment_id).order_by(ExperimentTrial.ordinal)))
                    step_id=step.id;experiment_id=step.experiment_id;trial_ids=[t.id for t in trials]
                run_ids=[]
                for trial_id in trial_ids:
                    queued=await call('submit_backtest',{'topic_id':topic['id'],'step_id':step_id,'trial_id':str(trial_id),'idempotency_key':str(trial_id)})
                    # Claim this fixture's durable job. Other tests may have intentionally queued jobs.
                    with SessionLocal() as db:
                        job=db.get(BacktestJob,UUID(queued['job_id']));job.status='running';job.claimed_by='stdio-test';job.attempt=1;db.commit()
                    await asyncio.to_thread(jobs.execute_backtest_job,UUID(queued['job_id']),worker_id='stdio-test')
                    state=await call('get_backtest_status',{'job_id':queued['job_id']})
                    self.assertEqual(state['status'],'completed')
                    summary=await call('get_backtest_summary',{'run_id':queued['run_id']})
                    self.assertIsInstance(summary['metrics']['total_return'],float)
                    run_ids.append(queued['run_id'])
                compared=await call('compare_results',{'run_ids':run_ids[:2],'metrics':['total_return','max_drawdown']})
                self.assertEqual(compared['comparisons'][0]['metrics']['total_return']['sample_size'],2)
                with SessionLocal() as db:tick(db);db.commit()
                context=await call('get_research_context',{'topic_id':topic['id']})
                self.assertIsNotNone(context['task'])
                ref=f'quant://experiment/{experiment_id}/summary'
                resource=await client.read_resource(ref);self.assertTrue(resource.contents)
                result=await call('submit_ai_task_result',{'task_id':context['task']['id'],'result':{'version':context['task']['version'],'outcome':'conclude','analysis':'Synthetic native acceptance completed; no profitability inference.','evidence_refs':[ref]},'idempotency_key':suffix})
                self.assertEqual(result['topic_status'],'completed')
                (Path(tempfile.gettempdir()) / 'quant-ai-stdio-evidence.json').write_text(__import__('json').dumps({'topic_id':topic['id'],'experiment_id':str(experiment_id),'run_ids':run_ids,'comparison':compared},indent=2))
