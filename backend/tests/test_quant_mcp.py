import sys
import subprocess
import unittest
from unittest.mock import patch
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker
from src.models.tables import Base, ResearchAudit
from src.mcp.server import invoke, TOOLS
from backend.tests.research_fixtures import create_project

class QuantMCPTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://');Base.metadata.create_all(self.engine)
        self.factory=sessionmaker(self.engine,expire_on_commit=False)
        with self.factory() as db:
            self.project_id = create_project(db); db.commit()
        self.patcher=patch('src.mcp.server.SessionLocal',self.factory);self.patcher.start()
    def tearDown(self):self.patcher.stop();self.engine.dispose()
    def test_allowlist_and_import_have_no_application_or_scheduler_side_effect(self):
        self.assertEqual(set(TOOLS), {
            'get_attached_context', 'read_attached_context', 'read_attached_image', 'save_research_document', 'read_research_history',
            'get_project_context', 'list_project_topics', 'get_project_evidence', 'save_project_summary', 'save_research_task_draft',
            'promote_research_task_draft', 'search_research_sources', 'read_research_source',
            'list_strategies', 'get_strategy', 'list_stock_baskets', 'check_data_coverage',
            'submit_backtest', 'get_backtest_status', 'get_backtest_summary', 'compare_results',
            'create_research_topic', 'list_research_topics', 'get_research_topic',
            'validate_research_plan', 'save_research_plan', 'get_research_context',
            'submit_ai_task_result', 'cancel_research',
            'get_engineering_spec', 'save_engineering_spec',
            'search_knowledge', 'read_knowledge', 'get_knowledge_extraction_context', 'save_knowledge_extraction',
        })
        completed=subprocess.run([sys.executable,'-c',"import sys; import src.mcp.server; assert 'src.main' not in sys.modules; assert not any('signal_center' in m or 'paper_trading_scheduler' in m or 'agentops' in m for m in sys.modules)"],capture_output=True,text=True)
        self.assertEqual(completed.returncode,0,completed.stderr)
        result,error=invoke('approve_research_plan',{})
        self.assertTrue(error);self.assertEqual(result['error_code'],'unknown_tool')
    def test_invalid_input_is_audited_without_echoing_untrusted_secrets(self):
        result,error=invoke('create_research_topic',{'project_id':self.project_id,'research_kind':'new_strategy','question':'x','idempotency_key':'k','api_key':'secret-sentinel'})
        self.assertTrue(error);self.assertNotIn('secret-sentinel',str(result))
        with self.factory() as db:
            audit=db.scalar(select(ResearchAudit));self.assertEqual(audit.result_status,'failed');self.assertEqual(audit.error_code,'invalid_params')
    def test_summary_keeps_unavailable_delisting_sensitivity_and_reason(self):
        from datetime import date
        from src.models.tables import Strategy, StrategyRun
        with self.factory() as db:
            strategy=Strategy(strategy_key='mcp-summary',name='MCP summary',strategy_type='mean_reversion',version=1,params={})
            db.add(strategy);db.flush()
            run=StrategyRun(strategy_id=strategy.id,strategy_version=1,mode='backtest',status='completed',
                window_start=date(2024,1,1),window_end=date(2024,12,31),summary_metrics={
                    'delisting_zero_write_off':12.5,'delisting_last_close_sensitivity':None,
                    'metric_unavailable_reasons':{'delisting_last_close_sensitivity':'counterfactual_not_simulated'}})
            db.add(run);db.commit();identity=str(run.id)
        result,error=invoke('get_backtest_summary',{'run_id':identity})
        self.assertFalse(error)
        self.assertEqual(result['metrics']['delisting_zero_write_off'],12.5)
        self.assertIsNone(result['metrics']['delisting_last_close_sensitivity'])
        self.assertEqual(result['metric_unavailable_reasons']['delisting_last_close_sensitivity'],'counterfactual_not_simulated')
    def test_write_hash_conflict_and_pagination_bounds(self):
        first,error=invoke('create_research_topic',{'project_id':self.project_id,'research_kind':'new_strategy','question':'one','idempotency_key':'k'});self.assertFalse(error)
        self.assertEqual(first['creation_context']['creation_origin'], 'codex')
        from src.research import navigation, workspace
        with self.factory() as db:
            self.assertEqual(workspace.detail(db, first['id'])['summary']['creation_origin'], 'codex')
            self.assertEqual(navigation.research(db, self.project_id)['items'][0]['creation_origin'], 'codex')
        replay,error=invoke('create_research_topic',{'project_id':self.project_id,'research_kind':'new_strategy','question':'one','idempotency_key':'k'});self.assertEqual(first,replay)
        changed,error=invoke('create_research_topic',{'project_id':self.project_id,'research_kind':'new_strategy','question':'two','idempotency_key':'k'});self.assertTrue(error);self.assertEqual(changed['error_code'],'idempotency_conflict')
        result,error=invoke('list_stock_baskets',{'limit':201});self.assertTrue(error)
