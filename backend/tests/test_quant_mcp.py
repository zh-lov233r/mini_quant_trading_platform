import sys
import subprocess
import unittest
from unittest.mock import patch
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker
from src.models.tables import Base, ResearchAudit
from src.mcp.server import invoke, TOOLS

class QuantMCPTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://');Base.metadata.create_all(self.engine)
        self.factory=sessionmaker(self.engine,expire_on_commit=False)
        self.patcher=patch('src.mcp.server.SessionLocal',self.factory);self.patcher.start()
    def tearDown(self):self.patcher.stop();self.engine.dispose()
    def test_allowlist_and_import_have_no_application_or_scheduler_side_effect(self):
        self.assertEqual(len(TOOLS),20)
        self.assertTrue({'get_project_context','list_project_topics','get_project_evidence','save_project_summary'}.issubset(TOOLS))
        completed=subprocess.run([sys.executable,'-c',"import sys; import src.mcp.server; assert 'src.main' not in sys.modules; assert not any('signal_center' in m or 'paper_trading_scheduler' in m or 'agentops' in m for m in sys.modules)"],capture_output=True,text=True)
        self.assertEqual(completed.returncode,0,completed.stderr)
        result,error=invoke('approve_research_plan',{})
        self.assertTrue(error);self.assertEqual(result['error_code'],'unknown_tool')
    def test_invalid_input_is_audited_without_echoing_untrusted_secrets(self):
        result,error=invoke('create_research_topic',{'question':'x','idempotency_key':'k','api_key':'secret-sentinel'})
        self.assertTrue(error);self.assertNotIn('secret-sentinel',str(result))
        with self.factory() as db:
            audit=db.scalar(select(ResearchAudit));self.assertEqual(audit.result_status,'failed');self.assertEqual(audit.error_code,'invalid_params')
    def test_write_hash_conflict_and_pagination_bounds(self):
        first,error=invoke('create_research_topic',{'question':'one','idempotency_key':'k'});self.assertFalse(error)
        replay,error=invoke('create_research_topic',{'question':'one','idempotency_key':'k'});self.assertEqual(first,replay)
        changed,error=invoke('create_research_topic',{'question':'two','idempotency_key':'k'});self.assertTrue(error);self.assertEqual(changed['error_code'],'idempotency_conflict')
        result,error=invoke('list_stock_baskets',{'limit':201});self.assertTrue(error)
