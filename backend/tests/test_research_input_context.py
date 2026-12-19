"""Compact model input retains task ownership, exact requests and frozen references."""
from contextlib import contextmanager
from datetime import date, timedelta
import json
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import select

from backend.tests import test_codex_research as fixtures
from src.codex import service as chat
from src.codex.scope import actor
from src.models.tables import AITask, CodexTurn, ResearchPlan, ResearchStep, ResearchTopic, Strategy, StrategyRun
from src.research import service as r
from src.research.context_schemas import HistoryRead
from src.research.history import ensure_pending_revisions_read, read_research_history
from src.workers.codex_worker import recent_messages


class ResearchInputContextTests(TestCase):
    setUp = fixtures.ChatTests.setUp
    tearDown = fixtures.ChatTests.tearDown
    message = fixtures.ChatTests.message

    def plan(self):
        now = chat.now()
        topic = self.db.get(ResearchTopic, self.topic)
        plan = ResearchPlan(topic_id=topic.id, revision=1, approved_at=now - timedelta(minutes=2),
            spec={'kind': 'adaptive_backtest', 'name': 'Frozen scope', 'initial_candidates': [{'overrides': {}}]},
            snapshot={'universe': {'symbols': ['DO_NOT_AUTO_INJECT']}})
        self.db.add(plan); self.db.flush()
        topic.current_plan_id = plan.id
        self.db.scalar(select(AITask).where(AITask.topic_id == topic.id)).status = 'completed'
        step = ResearchStep(topic_id=topic.id, plan_id=plan.id, sequence=1,
            step_type='development', executor_type='quant', status='waiting_external')
        self.db.add(step); self.db.flush()
        task = AITask(topic_id=topic.id, step_id=step.id, task_type='final_review', version=2,
            context_manifest={'round': 1, 'evidence_uri': 'quant://study/assigned/summary'},
            requested_output_schema={'large': 'DO_NOT_AUTO_INJECT'})
        self.db.add(task); self.db.commit()
        return topic, plan, task

    def analysis(self, plan, task):
        turn = CodexTurn(conversation_id=self.topic, config_id=self.config['id'], plan_id=plan.id,
            ai_task_id=task.id, task_version=task.version, generation=1, kind='analysis', status='running',
            user_text='Analyze assigned evidence', context_manifest={})
        self.db.add(turn); self.db.commit()
        return turn

    @contextmanager
    def acting(self, turn):
        token = actor.set(dict(conversation_id=self.topic, topic_id=self.topic,
            turn_id=turn.id, generation=turn.generation))
        try:
            yield
        finally:
            actor.reset(token)

    def test_context_uses_assigned_task_and_retains_complete_task_constraints(self):
        topic, plan, task = self.plan()
        topic.creation_context = {'promoted_task': dict(question='Original question', objective='Objective',
            constraints='Keep this exact user requirement' * 100, scope='2024–2026',
            open_questions=['Unresolved question'], discussion_summary='Prior decisions')}
        other = AITask(topic_id=topic.id, task_type='final_review', requested_output_schema={})
        self.db.add(other); self.db.commit()
        turn = self.analysis(plan, task)
        with self.acting(turn), patch('src.research.service.experiment_summary', side_effect=AssertionError('No eager results')):
            value = r.get_context(self.db, topic.id)
            self.assertEqual(value['schema_version'], 2)
            self.assertEqual(value['task']['id'], task.id)
            self.assertEqual(value['task']['version'], 2)
            self.assertEqual(value['task_card'], topic.creation_context['promoted_task'])
            self.assertEqual(value['plan']['spec'], plan.spec)
            self.assertNotIn('snapshot', value['plan'])
            self.assertNotIn('experiment_summaries', value)
            self.assertNotIn('requested_output_schema', value['task'])
            with self.assertRaisesRegex(r.ResearchError, 'assigned'):
                r.get_context(self.db, topic.id, other.id)
            task.version += 1; self.db.flush()
            with self.assertRaisesRegex(r.ResearchError, 'version has changed'):
                r.get_context(self.db, topic.id)

    def test_external_context_requires_explicit_task_when_ambiguous(self):
        topic, _, task = self.plan()
        self.db.add(AITask(topic_id=topic.id, task_type='final_review', requested_output_schema={}))
        self.db.commit()
        selection = r.get_context(self.db, topic.id)
        self.assertIsNone(selection['task'])
        self.assertTrue(selection['task_selection_required'])
        self.assertEqual(len(selection['task_options']), 2)
        self.assertIn(task.id, [item['id'] for item in selection['task_options']])
        self.assertEqual(r.get_context(self.db, topic.id, task.id)['task']['id'], task.id)

    def test_chat_preserves_twelve_thousand_character_requests_and_pages_older_answers(self):
        prior = []
        for index in range(8):
            source = self.message('x' * 12000 if index == 7 else f'Instruction {index}', f'message-{index}')
            source.status = 'completed'
            source.assistant_text = 'Detailed previous answer ' * 100
            prior.append(source)
        self.db.commit()
        turn = self.message('Current request', 'current')
        history = recent_messages(self.db, turn)
        self.assertEqual(len(history['messages']), 6)
        self.assertEqual(history['messages'][-1]['request'], 'x' * 12000)
        self.assertEqual(len(history['messages'][-1]['reply']), 240)
        self.assertTrue(history['truncated'])
        page = read_research_history(self.db, HistoryRead(offset=6, limit=2), turn)
        self.assertEqual(page['total'], 8)
        self.assertEqual({item['id'] for item in page['items']}, {prior[0].id, prior[1].id})
        exact = read_research_history(self.db, HistoryRead(turn_id=prior[0].id, field='assistant_text',
            text_offset=240, text_limit=2000), turn)
        self.assertEqual(exact['text'], prior[0].assistant_text[240:2240])

    def test_analysis_omits_long_answers_and_requires_every_pending_revision_character(self):
        topic, plan, task = self.plan()
        revision = self.message('保留完整用户修订' * 1500, 'revision')
        revision.status = 'completed'; revision.assistant_text = 'Long narrative ' * 1000
        self.db.commit()
        turn = self.analysis(plan, task)
        self.assertEqual(recent_messages(self.db, turn)['messages'], [])
        with self.acting(turn):
            pending = r.get_context(self.db, topic.id)['pending_user_revisions']
            self.assertEqual(pending['total'], 1)
            self.assertFalse(pending['items'][0]['complete'])
            with self.assertRaisesRegex(r.ResearchError, 'pending user revisions'):
                ensure_pending_revisions_read(self.db, topic, task)
            for start in (0, 8000):
                read_research_history(self.db, HistoryRead(turn_id=revision.id, field='user_text',
                    text_offset=start, text_limit=4000))
            with self.assertRaises(r.ResearchError):
                ensure_pending_revisions_read(self.db, topic, task)
            read_research_history(self.db, HistoryRead(turn_id=revision.id, field='user_text', text_offset=4000, text_limit=4000))
            ensure_pending_revisions_read(self.db, topic, task)

    def test_inline_revision_is_exact_and_later_or_foreign_messages_are_unreadable(self):
        topic, plan, task = self.plan()
        revision = self.message('Use the revised cost assumptions exactly', 'short-revision')
        revision.status = 'completed'; self.db.commit()
        turn = self.analysis(plan, task)
        future = self.message('Later message', 'future')
        future.created_at = turn.created_at + timedelta(seconds=1)
        other = ResearchTopic(project_id=self.project_id, research_kind='diagnosis', title='Other', question='Other')
        self.db.add(other); self.db.flush()
        foreign = CodexTurn(conversation_id=other.id, config_id=self.config['id'], generation=1,
            user_text='Private unrelated task', status='completed', created_at=turn.created_at - timedelta(seconds=1))
        self.db.add(foreign); self.db.commit()
        with self.acting(turn):
            pending = r.get_context(self.db, topic.id)['pending_user_revisions']
            self.assertEqual(pending['items'][0]['text'], revision.user_text)
            self.assertTrue(pending['items'][0]['complete'])
            ensure_pending_revisions_read(self.db, topic, task)
            for source in (future, foreign):
                with self.assertRaisesRegex(r.ResearchError, 'outside the current'):
                    read_research_history(self.db, HistoryRead(turn_id=source.id, field='user_text'))

    def test_hidden_historical_reply_keeps_user_revision_but_exposes_no_answer_or_references(self):
        source = self.message('Original user request', 'prior'); source.status = 'completed'
        source.assistant_text = 'Unavailable evidence'; self.db.commit()
        turn = self.message('Next question', 'next')
        with patch('src.research.projects.turn_visibility', return_value='sealed_holdout'):
            page = read_research_history(self.db, HistoryRead(), turn)
            self.assertEqual(page['items'][0]['request_preview'], source.user_text)
            self.assertEqual(page['items'][0]['reply_preview'], '')
            with self.assertRaisesRegex(r.ResearchError, 'unavailable references'):
                read_research_history(self.db, HistoryRead(turn_id=source.id, field='assistant_text'), turn)
            value = read_research_history(self.db, HistoryRead(turn_id=source.id, field='user_text'), turn)
            self.assertEqual(value['text'], source.user_text)

    def test_saved_analysis_seal_also_hides_chat_history_and_exact_history_reads(self):
        from src.research.projects import turn_visibility
        from src.research.workbench import analysis_page
        topic, plan, task = self.plan()
        plan.spec = {**plan.spec, 'sealed_holdout': {'startDate': '2025-01-01', 'endDate': '2025-01-31'}}
        strategy = Strategy(strategy_key='sealed-history', name='Sealed history', strategy_type='trend',
            version=1, params={})
        self.db.add(strategy); self.db.flush()
        run = StrategyRun(strategy_id=strategy.id, strategy_version=1, mode='backtest', status='completed',
            window_start=date(2025, 1, 2), window_end=date(2025, 1, 31), config_snapshot={})
        self.db.add(run); self.db.flush()
        uri = f'quant://backtest/{run.id}/summary'
        topic.source = {'type': 'backtest', 'id': str(run.id), 'uri': uri}
        task.status = 'completed'
        task.result = {'analysis': 'PRIVATE_ANALYSIS', 'outcome': 'conclude', 'evidence_refs': [uri]}
        source = self.analysis(plan, task)
        source.status = 'completed'; source.assistant_text = 'PRIVATE_ANALYSIS'
        self.db.commit()
        current = self.message('Explain the earlier run', 'followup')
        self.assertEqual(analysis_page(self.db, topic.id, task.id)['unavailable_reason'], 'sealed_holdout')
        self.assertEqual(turn_visibility(self.db, source), 'sealed_holdout')
        history = chat.history(self.db, topic.id)
        previous = next(item for item in history['items'] if item['id'] == source.id)
        self.assertEqual(previous['assistant_text'], '')
        self.assertEqual(previous['error_code'], 'sealed_holdout')
        page = read_research_history(self.db, HistoryRead(), current)
        hidden = next(item for item in page['items'] if item['id'] == source.id)
        self.assertEqual(hidden['reply_preview'], '')
        with self.assertRaisesRegex(r.ResearchError, 'unavailable references'):
            read_research_history(self.db, HistoryRead(turn_id=source.id, field='assistant_text'), current)
        request = read_research_history(self.db, HistoryRead(turn_id=source.id, field='user_text'), current)
        self.assertEqual(request['text'], source.user_text)

    def test_old_artifacts_supply_only_short_directories_and_old_answer_is_readable_on_demand(self):
        from src.research import context_service as context
        _, plan, task = self.plan()
        plan_text = 'Full frozen plan detail ' * 400
        analysis_text = 'Full analysis evidence ' * 500
        plan.spec = {**plan.spec, 'hypothesis': plan_text}
        task.status = 'completed'
        task.result = {'analysis': analysis_text, 'outcome': 'conclude', 'evidence_refs': []}
        source = self.message('Original request', 'artifact-source')
        source.status = 'completed'; source.plan_id = plan.id; source.ai_task_id = task.id
        source.task_version = task.version; source.assistant_text = analysis_text
        self.db.commit()
        current = self.message('Read the earlier answer if needed', 'artifact-current')
        original = context.turn_artifacts(self.db, source)
        self.assertEqual(len(original), 2)
        self.assertIn(plan_text, json.dumps(original, ensure_ascii=False))
        self.assertIn(analysis_text, json.dumps(original, ensure_ascii=False))
        for result in (recent_messages(self.db, current), read_research_history(self.db, HistoryRead(), current)):
            encoded = json.dumps(result, ensure_ascii=False)
            self.assertNotIn(plan_text, encoded)
            self.assertNotIn(analysis_text, encoded)
            container = result.get('messages', result.get('items'))[0]
            artifacts = container['artifacts']
            self.assertEqual({item['reference']['kind'] for item in artifacts}, {'plan', 'analysis'})
            self.assertTrue(all('summary' not in item for item in artifacts))
            pointer = artifacts[0]
            exact = read_research_history(self.db, HistoryRead(turn_id=pointer['source_turn_id'],
                field=pointer['field'], text_offset=240, text_limit=4000), current)
            self.assertEqual(exact['text'], analysis_text[240:4240])
        # A history card grants access to the saved answer, not new attached-reference permissions.
        from src.research.context_schemas import ContextRead
        with self.assertRaisesRegex(r.ResearchError, 'not attached'):
            context.read_context(self.db, ContextRead(reference=original[0]['reference']), current)
