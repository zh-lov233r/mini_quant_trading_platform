"""Knowledge publishing and extraction use local fixtures, never model/vendor calls."""
from contextlib import contextmanager
from datetime import date
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from sqlalchemy import select, func
from backend.tests import test_codex_research as fixtures
from backend.tests.research_fixtures import create_project
from src.codex import service as codex
from src.codex.scope import actor
from src.knowledge import service as k, extraction as e, assets, schemas as s
from src.knowledge.models import KnowledgeJob, KnowledgeJobStep, KnowledgeItem, KnowledgeRevision
from src.models.tables import (CodexConversation, CodexTurn, ResearchTopic, ResearchConclusion,
    ResearchPlan, ResearchProject, AITask, Strategy, StrategyRun)
from src.research import service as r


@contextmanager
def acting(turn):
    from sqlalchemy.orm import object_session
    object_session(turn).flush()
    token = actor.set(dict(conversation_id=turn.conversation_id, turn_id=turn.id, generation=turn.generation))
    try: yield
    finally: actor.reset(token)


class KnowledgeTests(TestCase):
    def setUp(self):
        fixtures.ChatTests.setUp(self)
        self.db.autoflush = False
    tearDown = fixtures.ChatTests.tearDown

    def content(self, title='Costs matter', **extra):
        return dict(title=title, summary='Observed only within the stated scope', content='Use the approved costs and next-session fills.',
            applicability='US equities, daily bars', limitations='No live profitability inference', **extra)

    def published(self, **extra):
        value = k.create(self.db, s.CreateItem(**self.content(**extra)), f'item-{self.db.scalar(select(func.count()).select_from(KnowledgeItem))}')
        return k.review(self.db, value['id'], 1, s.Review(decision='approve', expected_source_fingerprint=value['source_fingerprint']), 'approve-'+value['id'])

    def extraction_config(self, max_auto_turns=20, max_auto_tokens=100000):
        return e.configure(self.db, s.ExtractionConfig(model='a', effort='low', max_auto_turns=max_auto_turns,
            max_auto_tokens=max_auto_tokens, timeout_seconds=600), f'cfg-{max_auto_turns}-{max_auto_tokens}')

    def extraction_turn(self):
        e.queue(self.db); self.db.flush()
        turn = codex.claim(self.db)
        self.assertIsNotNone(turn)
        turn.status = 'running'; self.db.flush()
        return turn

    def complete(self, turn, result=None, tokens=100):
        with acting(turn):
            context = e.read_context(self.db, s.ExtractionRead())
            while context['next_offset'] is not None:
                context = e.read_context(self.db, s.ExtractionRead(offset=context['next_offset']))
            value = e.save_result(self.db, result or s.ExtractionResult(lessons=[s.KnowledgeContent(**self.content())], coverage_note='All assigned content read.'))
        codex.record_usage(self.db, turn, {'total': {'totalTokens': tokens}})
        codex.finish(self.db, turn.id, 'completed'); self.db.flush()
        return value

    def conclusion(self, plan_enabled=False):
        topic = self.db.get(ResearchTopic, self.topic); topic.status = 'completed'
        task = self.db.scalar(select(AITask).where(AITask.topic_id == topic.id)); task.status='completed'
        task.result = dict(analysis='Research finding', evidence_refs=[])
        self.db.add(ResearchConclusion(topic_id=topic.id, task_id=task.id, text='Conservative costs are necessary.', evidence_refs=[]))
        plan = ResearchPlan(topic_id=topic.id, revision=1, approved_at=codex.now(), spec={},
            snapshot={'knowledge_extraction': {'enabled': True}} if plan_enabled else {})
        self.db.add(plan); self.db.flush(); topic.current_plan_id=plan.id
        c=self.db.get(CodexConversation,topic.id);c.approved_plan_id=plan.id;c.approved_config_id=self.config['id'];c.paused=False
        self.db.flush(); return topic, plan

    def test_publication_versions_conflicts_and_withdrawal_are_human_only(self):
        draft=k.create(self.db,s.CreateItem(**self.content()),'manual')
        self.assertEqual(k.search(self.db,s.SearchKnowledge())['total'],0)
        with self.assertRaises(r.ResearchError): k.review(self.db,draft['id'],1,s.Review(decision='approve',expected_source_fingerprint='0'*64),'bad')
        first=k.review(self.db,draft['id'],1,s.Review(decision='approve',expected_source_fingerprint=draft['source_fingerprint']),'publish')
        other=self.published(title='Conflicting observation',conflicts_with=[first['id']])
        self.assertEqual(other['conflicts_with'],[first['id']])
        modified=k.edit(self.db,first['id'],s.EditItem(base_revision=1,**self.content(title='Updated scope')),'edit')
        self.assertEqual(modified['status'],'pending_review');self.assertEqual(k.search(self.db,s.SearchKnowledge(q='Costs'))['items'][0]['revision'],1)
        turn=fixtures.ChatTests.message(self);turn.status='running'
        with acting(turn):
            with self.assertRaises(r.ResearchError): k.review(self.db,first['id'],2,s.Review(decision='approve',expected_source_fingerprint=modified['source_fingerprint']),'ai-review')
        k.review(self.db,first['id'],2,s.Review(decision='approve',expected_source_fingerprint=modified['source_fingerprint']),'publish2')
        self.assertEqual(k.read(self.db,s.ReadKnowledge(item_id=first['id'],revision=1))['status'],'superseded')
        k.withdraw(self.db,first['id'],s.Withdraw(revision=2,reason='Evidence withdrawn'),'withdraw')
        with self.assertRaises(r.ResearchError):k.read(self.db,s.ReadKnowledge(item_id=first['id'],revision=1))

    def test_approved_research_reads_exact_old_revision_and_no_new_knowledge(self):
        first=self.published(); turn=fixtures.ChatTests.message(self);turn.status='running'
        with acting(turn):
            k.search(self.db,s.SearchKnowledge());k.read(self.db,s.ReadKnowledge(item_id=first['id'],revision=1))
        topic=self.db.get(ResearchTopic,self.topic)
        plan=ResearchPlan(topic_id=topic.id,revision=1,approved_at=codex.now(),spec={},snapshot={})
        self.db.add(plan);self.db.flush();k.freeze_plan(self.db,plan.id,turn)
        turn.plan_id=plan.id
        revised=k.edit(self.db,first['id'],s.EditItem(base_revision=1,**self.content(title='New version')),'new')
        k.review(self.db,first['id'],2,s.Review(decision='approve',expected_source_fingerprint=revised['source_fingerprint']),'v2')
        self.published(title='Another global lesson')
        with acting(turn):
            result=k.search(self.db,s.SearchKnowledge())
            self.assertEqual([(x['id'],x['revision']) for x in result['items']],[(first['id'],1)])
            with self.assertRaises(r.ResearchError): k.read(self.db,s.ReadKnowledge(item_id=first['id'],revision=2))

    def test_source_move_archive_staleness_and_real_holdout_sealing(self):
        topic,plan=self.conclusion(); frozen=k.source(self.db,topic)
        item=KnowledgeItem(kind='lesson',source_project_id=topic.project_id,source_topic_id=topic.id)
        self.db.add(item);self.db.flush();rev=k.add_revision(self.db,item,s.KnowledgeContent(**self.content()),[frozen])
        k.review(self.db,item.id,1,s.Review(decision='approve',expected_source_fingerprint=rev.source_fingerprint),'source-approve')
        original=topic.project_id;topic.project_id=create_project(self.db)
        self.db.get(ResearchProject,original).archived_at=codex.now();self.db.flush()
        self.assertEqual(k.detail(self.db,item.id)['status'],'published')
        conclusion=self.db.scalar(select(ResearchConclusion).where(ResearchConclusion.topic_id==topic.id));conclusion.text+=' Changed'
        self.db.flush();self.assertEqual(k.detail(self.db,item.id)['status'],'stale')
        # A real sealed run must hide the synthesis as well as its source list.
        strategy=Strategy(strategy_key='knowledge-seal',name='Knowledge seal',strategy_type='trend',version=1,params={})
        self.db.add(strategy);self.db.flush()
        run=StrategyRun(strategy_id=strategy.id,strategy_version=1,mode='backtest',status='completed',window_start=date(2025,1,2),window_end=date(2025,1,31),config_snapshot={})
        self.db.add(run);self.db.flush()
        uri=f'quant://backtest/{run.id}/summary';topic.source=dict(type='backtest',id=str(run.id),uri=uri)
        conclusion.evidence_refs=[uri];plan.spec={'sealed_holdout': {'startDate':'2025-01-01','endDate':'2025-01-31'}};self.db.flush()
        hidden=k.detail(self.db,item.id)
        self.assertEqual(hidden['status'],'unavailable');self.assertIsNone(hidden['content']);self.assertEqual(hidden['sources'],[])
        self.assertEqual(k.search(self.db,s.SearchKnowledge())['total'],0)
        candidate=e.history_candidates(self.db)['items'][0]
        self.assertEqual(candidate['status'],'protected');self.assertIsNone(candidate['source_fingerprint'])
        self.assertEqual(candidate['unavailable_reason'],'sealed_holdout');self.assertEqual(candidate['title'],'Unavailable research source')

    def test_document_chunking_merge_and_resume_do_not_repeat_completed_steps(self):
        with TemporaryDirectory() as directory,patch.dict('os.environ',{'KNOWLEDGE_FILES_DIR':directory}):
            asset=assets.upload(self.db,'paper.md',('α research\n'*3000).encode(),'asset')
            job=e.document(self.db,s.DocumentCreate(asset_id=asset['id'],title='Paper'),'document')
            self.assertEqual(job['status'],'paused');self.assertEqual(job['total_steps'],3)
            self.extraction_config(max_auto_turns=2)
            e.control(self.db,job['id'],s.JobControl(action='resume'),'resume')
            first=self.extraction_turn();self.complete(first)
            second=self.extraction_turn();self.complete(second)
            e.queue(self.db);self.db.flush()
            stored=self.db.get(KnowledgeJob,job['id']);self.assertEqual(stored.block_reason,'ai_budget_exhausted')
            self.assertFalse(e.workspace(self.db).paused)
            self.extraction_config(max_auto_turns=10)
            e.control(self.db,job['id'],s.JobControl(action='resume'),'resume2')
            while stored.status!='completed': self.complete(self.extraction_turn())
            self.assertEqual(stored.completed_steps,4);self.assertEqual(stored.total_steps,4)
            self.assertEqual(e.usage(self.db,job_id=stored.id)['turns'],4)
            self.assertEqual(len(stored.item_ids),1);self.assertEqual(k.detail(self.db,stored.item_ids[0])['status'],'pending_review')
            self.assertEqual(k.search(self.db,s.SearchKnowledge())['total'],0)

    def test_unknown_usage_blocks_future_jobs_and_failed_attempts_are_counted(self):
        with TemporaryDirectory() as directory,patch.dict('os.environ',{'KNOWLEDGE_FILES_DIR':directory}):
            self.extraction_config(max_auto_tokens=200)
            asset=assets.upload(self.db,'note.txt',b'One bounded source','note')
            job=e.document(self.db,s.DocumentCreate(asset_id=asset['id'],title='Note'),'note-job')
            turn=self.extraction_turn();codex.finish(self.db,turn.id,'failed','transport_failed');self.db.flush()
            self.assertEqual(e.usage(self.db)['unknown_turns'],1)
            with self.assertRaisesRegex(r.ResearchError,'cumulative'): e.control(self.db,job['id'],s.JobControl(action='retry'),'retry')
            codex.record_usage(self.db,turn,{'total':{'totalTokens':100}})
            e.control(self.db,job['id'],s.JobControl(action='retry'),'retry2')
            retried=self.extraction_turn();self.assertNotEqual(turn.id,retried.id);self.complete(retried,tokens=101)
            self.assertEqual(e.usage(self.db)['turns'],2);self.assertEqual(e.workspace(self.db).block_reason,'ai_token_budget_exhausted')

    def test_saved_final_result_survives_uncertain_remote_completion(self):
        topic,_=self.conclusion();self.extraction_config()
        job=e.history_scan(self.db,s.HistoryScan(topic_ids=[topic.id]),'historical')
        turn=self.extraction_turn()
        with acting(turn):
            e.read_context(self.db,s.ExtractionRead())
            e.save_result(self.db,s.ExtractionResult(lessons=[],coverage_note='No generalizable lessons.'))
        codex.finish(self.db,turn.id,'uncertain','dispatch_unconfirmed');self.db.flush()
        self.assertEqual(self.db.get(KnowledgeJob,job['id']).status,'completed')
        self.assertTrue(e.job_projection(self.db,self.db.get(KnowledgeJob,job['id']))['needs_call_reconciliation'])
        paused=e.control(self.db,job['id'],s.JobControl(action='pause'),'reconcile-completed-job');self.db.flush()
        self.assertTrue(turn.interrupt_requested);self.assertEqual(turn.status,'uncertain')
        self.assertEqual(paused['status'],'completed');self.assertTrue(paused['needs_call_reconciliation'])
        self.assertEqual(e.usage(self.db)['unknown_turns'],1)
        codex.finish(self.db,turn.id,'interrupted','unconfirmed_turn_stopped');self.db.flush()
        self.assertFalse(e.job_projection(self.db,self.db.get(KnowledgeJob,job['id']))['needs_call_reconciliation'])
        self.assertEqual(self.db.get(KnowledgeJob,job['id']).status,'completed')

    def test_new_research_uses_original_budget_but_old_research_only_explicit_batch(self):
        topic,plan=self.conclusion();e.queue(self.db);self.db.flush()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(KnowledgeJob)),0)
        self.extraction_config()
        history=e.history_scan(self.db,s.HistoryScan(topic_ids=[topic.id]),'explicit-history')
        self.assertEqual(self.db.get(KnowledgeJob,history['id']).conversation_id,e.WORKSPACE_ID)
        self.complete(self.extraction_turn());self.assertEqual(self.db.get(ResearchTopic,topic.id).status,'completed')
        self.assertEqual(e.history_scan(self.db,s.HistoryScan(topic_ids=[topic.id]),'explicit-history')['id'],history['id'])
        self.db.scalar(select(ResearchConclusion).where(ResearchConclusion.topic_id==topic.id)).text += ' New verified source revision.'
        plan.snapshot={'knowledge_extraction':{'enabled':True}};self.db.flush()
        e.queue(self.db);self.db.flush()
        auto=self.db.scalar(select(KnowledgeJob).where(KnowledgeJob.kind=='research_extract'))
        self.assertEqual(auto.conversation_id,topic.id)
        turn=codex.claim(self.db);self.assertEqual(turn.kind,'analysis');self.assertEqual(turn.plan_id,plan.id)
        turn.status='running';self.complete(turn)
        self.assertEqual(codex.token_usage(self.db,topic.id)['automatic']['total_tokens'],100)
        e.queue(self.db);self.db.flush();self.assertEqual(self.db.scalar(select(func.count()).select_from(KnowledgeJob).where(KnowledgeJob.kind=='research_extract')),1)

    def test_independent_knowledge_keeps_only_the_public_topic_as_source(self):
        topic, _ = self.conclusion(plan_enabled=True)
        self.db.get(ResearchProject, topic.project_id).is_independent = True
        self.db.flush()
        for route, field in [(e.jobs, 'project_id'), (e.history_candidates, 'project_id'), (k.list_items, 'source_project_id')]:
            with self.assertRaisesRegex(r.ResearchError, 'regular'):
                route(self.db, **{field: topic.project_id})
        candidate = s.HistoryCandidate.model_validate(e.history_candidates(self.db)['items'][0])
        self.assertIsNone(candidate.project_id)
        result = self.complete(self.extraction_turn())
        self.assertIsNone(e.jobs(self.db)['items'][0]['source_project_id'])
        lesson = k.detail(self.db, result['item_ids'][0])
        self.assertEqual(lesson['source_topic_id'], topic.id)
        self.assertIsNone(lesson['source_project_id'])
        self.assertIsNone(lesson['sources'][0]['project_id'])

    def test_private_attachment_id_cannot_be_reused_as_global_asset(self):
        from src.research import context_files
        with TemporaryDirectory() as directory,patch.dict('os.environ',{'RESEARCH_CONTEXT_FILES_DIR':directory}):
            private=context_files.upload(self.db,'private.txt',b'Private notes','private-owner','private')
            with self.assertRaises(r.ResearchError):e.document(self.db,s.DocumentCreate(asset_id=private['id'],title='No sharing grant'),'forbidden')

    def test_scanned_pages_require_explicit_selection_and_text_only_models_reject(self):
        from io import BytesIO
        from PIL import Image
        with TemporaryDirectory() as directory,patch.dict('os.environ',{'KNOWLEDGE_FILES_DIR':directory}):
            output=BytesIO();Image.new('RGB',(10,10),'red').save(output,format='PNG')
            asset=assets.upload(self.db,'scan.png',output.getvalue(),'scan');self.extraction_config()
            with self.assertRaises(r.ResearchError):e.document(self.db,s.DocumentCreate(asset_id=asset['id'],title='Scan'),'no-pages')
            e.document(self.db,s.DocumentCreate(asset_id=asset['id'],title='Scan',selected_pages=[1]),'selected')
            turn=self.extraction_turn()
            with self.assertRaises(r.ResearchError):e.input_images(self.db,turn,{'inputModalities':['text']})
            self.assertEqual(len(e.input_images(self.db,turn,{'inputModalities':['text','image']})),1)

    def test_extractor_capabilities_do_not_allow_research_or_approval(self):
        from src.codex.mcp_scope import guard, allowed_tools, KNOWLEDGE_TOOLS
        topic,_=self.conclusion();self.extraction_config();e.history_scan(self.db,s.HistoryScan(topic_ids=[topic.id]),'scope')
        turn=self.extraction_turn()
        env=dict(QUANT_CODEX_CONVERSATION_ID=turn.conversation_id,QUANT_CODEX_SCOPE_KIND='knowledge',QUANT_CODEX_TURN_ID=turn.id,QUANT_CODEX_GENERATION=str(turn.generation))
        token=actor.set(None)
        try:
            with patch.dict('os.environ',env):
                self.assertEqual(allowed_tools(),KNOWLEDGE_TOOLS)
                guard(self.db,'get_knowledge_extraction_context',{})
                for name in ['save_research_plan','submit_backtest','read_knowledge','save_project_summary']:
                    with self.assertRaises(r.ResearchError):guard(self.db,name,{})
                with self.assertRaises(r.ResearchError):guard(self.db,'read_resource',{'uri':f'quant://research/{topic.id}/conclusion'},True)
        finally:actor.reset(token)

    def test_failed_result_candidates_and_exact_source_deduplication_include_empty_lessons(self):
        from src.models.tables import ResearchExperiment
        topic=self.db.get(ResearchTopic,self.topic);topic.status='waiting_user'
        experiment=ResearchExperiment(research_topic_id=topic.id,idempotency_key='failed-source',status='failed',
            spec={},error_code='insufficient_sessions',error_message='Insufficient verified sessions')
        self.db.add(experiment);self.db.flush();self.extraction_config()
        candidates=e.history_candidates(self.db)
        self.assertEqual(candidates['total'],1);self.assertFalse(candidates['items'][0]['already_extracted'])
        job=e.history_scan(self.db,s.HistoryScan(topic_ids=[topic.id]),'failed-source')
        self.assertEqual(e.history_candidates(self.db)['items'][0]['status'],'queued')
        with self.assertRaisesRegex(r.ResearchError,'already extracted or queued'):
            e.history_scan(self.db,s.HistoryScan(topic_ids=[topic.id]),'duplicate-pending')
        self.complete(self.extraction_turn(),s.ExtractionResult(lessons=[],coverage_note='Failure is specific to incomplete data.'))
        self.assertEqual(e.history_candidates(self.db,only_unprocessed=True)['total'],0)
        self.assertEqual(e.history_candidates(self.db)['items'][0]['status'],'extracted')
        with self.assertRaises(r.ResearchError):e.history_scan(self.db,s.HistoryScan(topic_ids=[topic.id]),'duplicate-completed')
        experiment.error_message='New measured failure details';self.db.flush()
        self.assertEqual(e.history_candidates(self.db,only_unprocessed=True)['total'],1)
        self.assertEqual(e.history_candidates(self.db)['items'][0]['status'],'stale')
        self.assertNotEqual(e.history_scan(self.db,s.HistoryScan(topic_ids=[topic.id]),'changed-source')['id'],job['id'])

    def test_queued_automatic_pause_resume_keeps_the_assigned_task_version(self):
        topic,plan=self.conclusion(plan_enabled=True)
        e.queue(self.db);self.db.flush()
        job=self.db.scalar(select(KnowledgeJob));task=self.db.get(AITask,job.ai_task_id)
        queued=self.db.scalar(select(CodexTurn).where(CodexTurn.ai_task_id==task.id))
        e.control(self.db,job.id,s.JobControl(action='pause'),'pause-queued')
        e.control(self.db,job.id,s.JobControl(action='resume'),'resume-queued')
        self.assertEqual(task.version,queued.task_version)
        claimed=codex.claim(self.db);self.assertEqual(claimed.id,queued.id)
        claimed.status='running';self.complete(claimed)
        self.assertEqual(job.status,'completed')

    def test_approval_retains_frozen_knowledge_and_legacy_plan_has_no_new_extraction_call(self):
        from types import SimpleNamespace
        first=self.published();topic=self.db.get(ResearchTopic,self.topic);topic.status='waiting_user'
        refs=[dict(id=first['id'],revision=1,source_fingerprint=first['source_fingerprint'])]
        marker=dict(enabled=True,budget_scope='approved_topic_automatic',drafts_require_human_review=True)
        plan=ResearchPlan(topic_id=topic.id,revision=1,spec={},snapshot=dict(knowledge_refs=refs,knowledge_extraction=marker))
        self.db.add(plan);self.db.flush();topic.current_plan_id=plan.id;self.db.flush()
        with patch.object(r,'parse_plan',return_value=SimpleNamespace(kind='signal_effectiveness')),\
                patch.object(r,'validate_plan',return_value={'universe':{}}),\
                patch.object(r,'freeze_universe',return_value={}),patch.object(r,'queue_plan_steps'):
            codex.approve(self.db,topic.id,plan.id,self.config['id'],'approve-frozen')
        self.assertEqual(plan.snapshot['knowledge_refs'],refs)
        self.assertEqual(plan.snapshot['knowledge_extraction'],marker)
        topic.status='waiting_user'
        old=ResearchPlan(topic_id=topic.id,revision=2,spec={},snapshot={});self.db.add(old);self.db.flush();topic.current_plan_id=old.id;self.db.flush()
        with patch.object(r,'parse_plan',return_value=SimpleNamespace(kind='signal_effectiveness')),\
                patch.object(r,'validate_plan',return_value={'universe':{}}),\
                patch.object(r,'freeze_universe',return_value={}),patch.object(r,'queue_plan_steps'):
            codex.approve(self.db,topic.id,old.id,self.config['id'],'approve-legacy')
        self.assertNotIn('knowledge_extraction',old.snapshot)

    def test_mixed_pdf_coverage_and_explicit_image_pages_are_frozen(self):
        from io import BytesIO
        from reportlab.pdfgen.canvas import Canvas
        buffer=BytesIO();canvas=Canvas(buffer);canvas.drawString(30,750,'Extractable paper text');canvas.showPage();canvas.showPage();canvas.save()
        with TemporaryDirectory() as directory,patch.dict('os.environ',{'KNOWLEDGE_FILES_DIR':directory}):
            asset=assets.upload(self.db,'mixed.pdf',buffer.getvalue(),'mixed')
            self.assertFalse(asset['needs_selected_pages']);self.extraction_config()
            default=e.document(self.db,s.DocumentCreate(asset_id=asset['id'],title='Text only'),'mixed-text')
            turn=self.extraction_turn()
            with acting(turn):
                with self.assertRaises(r.ResearchError):e.save_result(self.db,s.ExtractionResult(lessons=[],coverage_note='Unread'))
                data=e.read_context(self.db,s.ExtractionRead())
                self.assertIn('not visually read',data['coverage'])
            self.complete(turn);summary=self.extraction_turn()
            self.assertEqual(e.input_images(self.db,summary,{'inputModalities':['image']}),[])
            self.complete(summary)
            item=self.db.get(KnowledgeJob,default['id']).item_ids[0]
            self.assertIn('not visually read',k.detail(self.db,item)['coverage_note'])
            explicit=e.document(self.db,s.DocumentCreate(asset_id=asset['id'],title='Text and selected figure',selected_pages=[2]),'mixed-image')
            turn=self.extraction_turn()
            self.assertEqual(len(e.input_images(self.db,turn,{'inputModalities':['text','image']})),1)
            self.assertEqual(self.db.get(KnowledgeJob,explicit['id']).manifest['selected_pages'],[2])

    def test_unavailable_new_automatic_source_pauses_only_its_job(self):
        topic,plan=self.conclusion(plan_enabled=True)
        conclusion=self.db.scalar(select(ResearchConclusion).where(ResearchConclusion.topic_id==topic.id))
        conclusion.evidence_refs=['quant://backtest/00000000-0000-0000-0000-000000000001/summary'];self.db.flush()
        e.queue(self.db);self.db.flush()
        job=self.db.scalar(select(KnowledgeJob).where(KnowledgeJob.kind=='research_extract'))
        self.assertEqual(job.status,'paused');self.assertEqual(job.total_steps,0)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(CodexTurn)),0)
        self.assertFalse(self.db.get(CodexConversation,topic.id).paused)

    def test_pause_explicitly_stops_uncertain_dispatch_without_erasing_unknown_usage(self):
        topic,_=self.conclusion();self.extraction_config()
        job=e.history_scan(self.db,s.HistoryScan(topic_ids=[topic.id]),'uncertain-source')
        turn=self.extraction_turn();codex.finish(self.db,turn.id,'uncertain','dispatch_unconfirmed');self.db.flush()
        e.control(self.db,job['id'],s.JobControl(action='pause'),'pause-uncertain');self.db.flush()
        self.assertTrue(turn.interrupt_requested);self.assertEqual(turn.status,'uncertain')
        self.assertEqual(e.usage(self.db)['unknown_turns'],1)
        self.assertIsNone(codex.claim(self.db))
        with self.assertRaises(r.ResearchError):e.control(self.db,job['id'],s.JobControl(action='resume'),'unsafe-resume')

    def test_related_old_knowledge_is_found_beyond_five_recent_items_without_filling_unrelated_results(self):
        from datetime import timedelta
        first=self.published(title='Cost measurement method',tags=['transaction_costs','market:us'])
        item=self.db.get(KnowledgeItem,first['id']);item.updated_at=codex.now()-timedelta(days=30);self.db.flush()
        for index in range(7):self.published(title=f'Calendar plumbing {index}',tags=['market:us'])
        self.published(title='Transaction costs for domestic stocks',tags=['transaction_costs','market:cn'])
        topic=self.db.get(ResearchTopic,self.topic);topic.question='Compare transaction costs for US equities'
        topic.baseline_snapshot={'strategy_type':'support_resistance'}
        turn=fixtures.ChatTests.message(self,text='Compare transaction costs for US equities')
        k.prefetch(self.db,turn)
        self.assertEqual([value['id'] for value in turn.context_manifest['knowledge_refs']],[first['id']])
        topic.question='Astronomy telescope';turn.user_text='Astronomy telescope';turn.context_manifest={}
        k.prefetch(self.db,turn)
        self.assertEqual(turn.context_manifest['knowledge_refs'],[])

    def test_chinese_and_english_tags_match_shared_methods_and_explicit_category_filter_remains_strict(self):
        first=self.published(title='稳健交易方法',tags=['滑点风险','slippage_control','market:us'])
        self.published(title='国内滑点测量',tags=['滑点风险','market:cn'])
        topic=self.db.get(ResearchTopic,self.topic);topic.question='美股如何控制滑点风险'
        topic.creation_context={'subjects':[{'kind':'strategy_type','strategy_type':'support_resistance'}]}
        turn=fixtures.ChatTests.message(self,text='美股如何控制滑点风险')
        k.prefetch(self.db,turn)
        self.assertEqual([value['id'] for value in turn.context_manifest['knowledge_refs']],[first['id']])
        self.assertEqual(k.search(self.db,s.SearchKnowledge(q='slippage'))['total'],1)
        self.assertEqual(k.search(self.db,s.SearchKnowledge(q='滑点风险'))['total'],2)
        self.assertEqual(k.search(self.db,s.SearchKnowledge(q='滑点风险',strategy_type='trend'))['total'],0)

    def test_segmented_knowledge_reads_merge_actual_character_ranges_and_freeze_them(self):
        first=self.published()
        turn=fixtures.ChatTests.message(self);turn.status='running'
        with acting(turn):
            k.search(self.db,s.SearchKnowledge())
            for offset, limit in [(8,4),(0,4),(2,5),(8,4),(5,5),(20,3)]:
                k.read(self.db,s.ReadKnowledge(item_id=first['id'],revision=1,offset=offset,limit=limit))
        read=turn.context_manifest['knowledge_reads'][0]
        self.assertEqual(read['read_ranges'],[[0,12],[20,23]])
        self.assertEqual(len(turn.context_manifest['knowledge_reads']),1)
        plan=ResearchPlan(topic_id=self.topic,revision=1,spec={},snapshot={});self.db.add(plan);self.db.flush()
        k.freeze_plan(self.db,plan.id,turn)
        self.assertEqual(plan.snapshot['knowledge_refs'],[read])
        self.assertIsNone(k.validate_refs(self.db,plan.snapshot['knowledge_refs']))


class KnowledgeApiTests(TestCase):
    def test_jobs_hide_published_source_details_after_sealing_but_keep_reconciliation(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from sqlalchemy import create_engine
        from sqlalchemy.pool import StaticPool
        from sqlalchemy.orm import sessionmaker
        from src.models.tables import Base, CodexConfiguration
        from src.knowledge.api import router
        from src.codex.security import require_browser
        from src.core.db import get_db
        engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        Base.metadata.create_all(engine);factory=sessionmaker(engine,autoflush=False,expire_on_commit=False)
        def database():
            with factory() as db: yield db
        app=FastAPI();app.include_router(router);app.dependency_overrides[get_db]=database
        app.dependency_overrides[require_browser]=lambda:None
        try:
            with factory() as db:
                project_id=create_project(db)
                topic=ResearchTopic(project_id=project_id,title='PRIVATE_SOURCE_TITLE',question='Source question',research_kind='diagnosis',status='completed')
                strategy=Strategy(strategy_key='job-seal',name='Job seal',strategy_type='trend',version=1,params={})
                db.add_all([topic,strategy]);db.flush()
                run=StrategyRun(strategy_id=strategy.id,strategy_version=1,mode='backtest',status='completed',window_start=date(2025,1,2),window_end=date(2025,1,31),config_snapshot={})
                db.add(run);db.flush();uri=f'quant://backtest/{run.id}/summary'
                topic.source=dict(type='backtest',id=str(run.id),uri=uri)
                task=AITask(topic_id=topic.id,task_type='diagnose',status='completed',requested_output_schema={})
                plan=ResearchPlan(topic_id=topic.id,revision=1,spec={},snapshot={},approved_at=codex.now())
                db.add_all([task,plan]);db.flush();topic.current_plan_id=plan.id
                db.add(ResearchConclusion(topic_id=topic.id,task_id=task.id,text='PRIVATE_SOURCE_BODY',evidence_refs=[uri]));db.flush()
                frozen=k.source(db,topic);conversation=e.workspace(db,create=True)
                config=CodexConfiguration(conversation_id=conversation.id,revision=1,model='a',effort='low',max_auto_turns=20,max_auto_tokens=100000,timeout_seconds=600)
                db.add(config);db.flush();conversation.config_id=conversation.approved_config_id=config.id
                job=KnowledgeJob(kind='research_extract',title='PRIVATE_SOURCE_TITLE',status='completed',idempotency_key='sealed-job',
                    request_hash=r.canonical_hash({}),conversation_id=conversation.id,config_id=config.id,
                    source_project_id=project_id,source_topic_id=topic.id,coverage_note='PRIVATE_MODEL_COVERAGE',manifest={'sources':[frozen]})
                db.add(job);db.flush();step=e.step(db,job,'PRIVATE_SOURCE_BODY',[frozen],'research',1);db.flush();step.status='completed';job.completed_steps=1
                item=KnowledgeItem(kind='lesson',source_project_id=project_id,source_topic_id=topic.id);db.add(item);db.flush()
                rev=k.add_revision(db,item,s.KnowledgeContent(title='PRIVATE_KNOWLEDGE',summary='Private finding',content='Private content'),[frozen],job.id)
                k.review(db,item.id,1,s.Review(decision='approve',expected_source_fingerprint=rev.source_fingerprint),'publish-source')
                job.item_ids=[item.id]
                turn=CodexTurn(conversation_id=conversation.id,config_id=config.id,generation=1,kind='knowledge',status='uncertain',
                    user_text='Extract',started_at=codex.now(),context_manifest={'knowledge_job_id':job.id,'knowledge_step_id':step.id})
                db.add(turn);db.flush();step.turn_id=turn.id
                plan.spec={'sealed_holdout':{'startDate':'2025-01-01','endDate':'2025-01-31'}}
                db.commit();job_id=job.id;item_id=item.id;turn_id=turn.id
            with TestClient(app) as client:
                for endpoint in ('/api/knowledge/jobs',f'/api/knowledge/jobs/{job_id}'):
                    response=client.get(endpoint);self.assertEqual(response.status_code,200)
                    self.assertNotIn('PRIVATE_',response.text);self.assertNotIn(item_id,response.text)
                    value=response.json()['items'][0] if endpoint.endswith('/jobs') else response.json()
                    self.assertEqual(value['status'],'completed');self.assertEqual(value['block_reason'],'sealed_holdout')
                    self.assertEqual(value['item_ids'],[]);self.assertIsNone(value['source_topic_id'])
                    self.assertTrue(value['needs_call_reconciliation']);self.assertEqual(value['usage']['unknown_turns'],1)
                paused=client.post(f'/api/knowledge/jobs/{job_id}/control',json={'action':'pause'},headers={'Idempotency-Key':'stop-sealed-uncertain'})
                self.assertEqual(paused.status_code,200);self.assertEqual(paused.json()['status'],'completed')
            with factory() as db:
                stored=db.get(KnowledgeJob,job_id)
                self.assertEqual(stored.title,'PRIVATE_SOURCE_TITLE');self.assertEqual(stored.coverage_note,'PRIVATE_MODEL_COVERAGE')
                self.assertEqual(stored.item_ids,[item_id]);self.assertIsNone(stored.block_reason)
                self.assertTrue(db.get(CodexTurn,turn_id).interrupt_requested)
        finally:engine.dispose()

    def test_http_contracts_upload_preview_review_and_not_found(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from sqlalchemy import create_engine
        from sqlalchemy.pool import StaticPool
        from sqlalchemy.orm import sessionmaker
        from src.models.tables import Base
        from src.knowledge.api import router
        from src.codex.security import require_browser
        from src.core.db import get_db
        engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        Base.metadata.create_all(engine);factory=sessionmaker(engine,autoflush=False,expire_on_commit=False)
        def database():
            with factory() as db: yield db
        app=FastAPI();app.include_router(router);app.dependency_overrides[get_db]=database
        app.dependency_overrides[require_browser]=lambda:None
        try:
            with TestClient(app) as client,TemporaryDirectory() as directory,patch.dict('os.environ',{'KNOWLEDGE_FILES_DIR':directory}):
                config=client.get('/api/knowledge/config');self.assertEqual(config.status_code,200);self.assertFalse(config.json()['configured'])
                created=client.post('/api/knowledge/items',json={'title':'Manual note','summary':'A bounded note','content':'Draft body'},headers={'Idempotency-Key':'item'})
                self.assertEqual(created.status_code,201);body=created.json();self.assertEqual(body['status'],'pending_review')
                published=client.post(f"/api/knowledge/items/{body['id']}/revisions/1/review",json={'decision':'approve','expected_source_fingerprint':body['source_fingerprint']},headers={'Idempotency-Key':'review'})
                self.assertEqual(published.status_code,200);self.assertEqual(published.json()['status'],'published')
                self.assertEqual(client.get('/api/knowledge/items').json()['total'],1)
                uploaded=client.post('/api/knowledge/assets',files={'file':('paper.md',b'Original paper text','text/markdown')},headers={'Idempotency-Key':'file'})
                self.assertEqual(uploaded.status_code,201);asset=uploaded.json()
                preview=client.get(f"/api/knowledge/assets/{asset['id']}/preview")
                self.assertEqual(preview.status_code,200);self.assertEqual(preview.json()['text'],'Original paper text')
                job=client.post('/api/knowledge/documents',json={'asset_id':asset['id'],'title':'Paper'},headers={'Idempotency-Key':'document'})
                self.assertEqual(job.status_code,201);self.assertEqual(job.json()['status'],'paused')
                from uuid import uuid4
                self.assertEqual(client.get(f'/api/knowledge/assets/{uuid4()}').status_code,404)
                self.assertEqual(client.get(f'/api/knowledge/jobs/{uuid4()}').status_code,404)
                operation=app.openapi()['paths']['/api/knowledge/items']['get']
                self.assertTrue(operation['responses']['200']['content']['application/json']['schema']['$ref'].endswith('/ItemPage'))
        finally: engine.dispose()
