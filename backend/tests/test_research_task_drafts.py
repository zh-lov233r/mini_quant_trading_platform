"""Automatic intake promotion, continuous chat and capability boundaries; no model calls."""
import os
import asyncio
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from datetime import date
from uuid import uuid4
from unittest import TestCase, skipUnless
from unittest.mock import patch, AsyncMock
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from backend.tests import test_codex_research as chat_fixtures
from backend.tests.research_fixtures import create_project
from src.codex import service as chat
from src.codex.schemas import ConfigurationInput, MessageInput
from src.codex.scope import actor
from src.codex.mcp_scope import PROJECT_TOOLS, guard
from src.models.tables import (ResearchProject, ResearchTaskDraft, ResearchTopic, ResearchConclusion, CodexTurn, CodexRuntime,
    CodexConversation, CodexConfiguration, Strategy, StrategyRun, AITask)
from src.research import task_drafts as d, task_chat as c, service as r, projects, workspace
from src.research.project_schemas import MembershipInput, ProjectPage
from src.research.schemas import WorkspaceDetailOut
from src.research.task_draft_schemas import (StartResearch, DraftUpdate, TaskProposal, SaveTaskDraft, TaskDraftOut,
    PromoteTaskDraft, DraftMessage, DraftControl, ResearchSourceRead, ResearchDiscovery)

CONFIG = ConfigurationInput(model='a', effort='low', max_auto_turns=5, timeout_seconds=None)
PROPOSAL = TaskProposal(research_kind='new_strategy', requires_new_computation=True, title='Test task', question='Does this work?', objective='Understand robustness',
    scope='US daily stocks', constraints='Only installed data sources', open_questions=['Which sample?'], discussion_summary='User wants evidence before proceeding')


@contextmanager
def acting(turn):
    token = actor.set({'project_id': turn.conversation_id, 'conversation_id': turn.conversation_id, 'turn_id': turn.id, 'generation': turn.generation})
    try: yield
    finally: actor.reset(token)


class TaskDraftTests(TestCase):
    setUp = chat_fixtures.ChatTests.setUp
    tearDown = chat_fixtures.ChatTests.tearDown

    def start(self, **kwargs):
        result = d.start(self.db, StartResearch(text='Research idea', configuration=CONFIG, **kwargs), str(uuid4()))
        self.db.commit(); return result

    def prepared(self, proposal=PROPOSAL):
        result = self.start()
        turn = chat.claim(self.db); turn.status = 'running'; self.db.commit()
        with acting(turn):
            card = d.save_ai(self.db, SaveTaskDraft(project_id=result['project_id'], draft_id=result['draft_id'], revision=1, proposal=proposal, idempotency_key='card'))
        self.db.commit()
        return result, PromoteTaskDraft(project_id=result['project_id'], draft_id=result['draft_id'], revision=card['revision'], idempotency_key='promote'), turn

    def promote(self, request, turn):
        with acting(turn): result = d.promote(self.db, request)
        self.db.commit(); return result

    def test_execution_intent_cannot_be_saved_as_read_only_diagnosis(self):
        from pydantic import ValidationError
        with self.assertRaisesRegex(ValidationError, 'New computation'):
            TaskProposal.model_validate({**PROPOSAL.model_dump(), 'research_kind': 'diagnosis'})
        with self.assertRaises(ValidationError):
            TaskProposal.model_validate({key: value for key, value in PROPOSAL.model_dump().items() if key != 'requires_new_computation'})
        value = TaskProposal.model_validate({**PROPOSAL.model_dump(), 'research_kind': 'diagnosis', 'requires_new_computation': False})
        self.assertFalse(value.requires_new_computation)

    def test_initial_short_title_is_replaced_once_and_never_overwrites_user_name(self):
        for manual in (False, True):
            with self.subTest(manual=manual):
                started = self.start()
                project = self.db.get(ResearchProject, started['project_id'])
                self.assertTrue(project.name.startswith('Research · '))
                if manual: project.name = 'My exact name'
                self.db.commit()
                d.update(self.db, project.id, started['draft_id'], DraftUpdate(revision=1, proposal=PROPOSAL), str(uuid4()))
                self.assertEqual(project.name, 'My exact name' if manual else 'Test task')

    def test_unknown_strategy_identity_is_a_reference_not_a_current_algorithm(self):
        strategy = Strategy(strategy_key='legacy', name='Legacy', strategy_type='ma_crossover', params={'signal': {}, 'risk': {}, 'execution': {}}, version=1)
        self.db.add(strategy); self.db.commit()
        value = d.freeze_subject(self.db, {'kind': 'strategy', 'id': str(strategy.id)})
        self.assertIsNone(value['strategy_snapshot']['algorithm_revision'])
        self.assertEqual(value['execution_status'], 'algorithm_unknown')

    def test_first_send_idempotent_unclassified_and_keeps_project_goal(self):
        request = StartResearch(project_id=self.project_id, text='New task goal', configuration=CONFIG)
        before = self.db.get(ResearchProject, self.project_id).goal
        first = d.start(self.db, request, 'start'); self.db.commit()
        self.assertEqual(first, d.start(self.db, request, 'start'))
        self.assertEqual(self.db.get(ResearchProject, self.project_id).goal, before)
        self.assertIsNone(self.db.get(ResearchTaskDraft, first['draft_id']).research_kind)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchTaskDraft)), 1)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(CodexTurn)), 1)

    def test_independent_intake_is_private_and_transfers_only_while_idle(self):
        request = StartResearch(text='Independent idea', configuration=CONFIG)
        started = d.start(self.db, request, 'independent')
        self.db.commit()
        self.assertEqual(started, d.start(self.db, request, 'independent'))
        origin, draft_id = started['project_id'], started['draft_id']
        self.assertIsNone(TaskDraftOut.model_validate(d.detail(self.db, origin, draft_id)).current_project_id)
        page = ProjectPage.model_validate(projects.list_projects(self.db))
        self.assertEqual([p.id for p in page.items], [self.project_id])
        with self.assertRaisesRegex(r.ResearchError, 'regular'):
            self.start(project_id=origin)
        self.db.rollback()
        move = MembershipInput(previous_project_id=origin, project_id=self.project_id)
        with self.assertRaisesRegex(r.ResearchError, 'pending'):
            projects.assign_draft(self.db, origin, draft_id, move, 'move')
        self.db.rollback()
        chat.finish(self.db, started['turn_id'], 'completed')
        target = self.db.get(ResearchProject, self.project_id)
        target.archived_at = chat.now()
        self.db.commit()
        with self.assertRaisesRegex(r.ResearchError, 'Restore'):
            projects.assign_draft(self.db, origin, draft_id, move, 'move')
        self.db.rollback()
        target.archived_at = None
        self.db.commit()
        moved = projects.assign_draft(self.db, origin, draft_id, move, 'move')
        self.db.commit()
        self.assertEqual(moved, projects.assign_draft(self.db, origin, draft_id, move, 'move'))
        self.assertEqual((moved['project_id'], moved['current_project_id']), (origin, target.id))
        with self.assertRaisesRegex(r.ResearchError, 'independent'):
            projects.assign_draft(self.db, origin, draft_id, move, 'stale')
        self.db.rollback()
        config = c.configuration(self.db, origin, draft_id, CONFIG, 'new-settings')
        c.message(self.db, origin, draft_id, DraftMessage(text='In project', config_id=config['id']), 'continue')
        self.db.commit()
        turn = chat.claim(self.db)
        turn.status = 'running'
        self.db.commit()
        self.assertEqual(turn.context_manifest['project']['id'], target.id)
        env = {'QUANT_CODEX_CONVERSATION_ID': origin, 'QUANT_CODEX_SCOPE_KIND': 'project',
            'QUANT_CODEX_TURN_ID': turn.id, 'QUANT_CODEX_GENERATION': str(turn.generation)}
        with acting(turn), patch.dict(os.environ, env):
            with self.assertRaisesRegex(r.ResearchError, 'bound'):
                guard(self.db, 'get_project_context', {'project_id': origin})
            guard(self.db, 'get_project_context', {'project_id': target.id})
            self.assertEqual(projects.context(self.db, target.id)['task_draft']['id'], draft_id)
            card = d.save_ai(self.db, SaveTaskDraft(project_id=target.id, draft_id=draft_id, revision=1,
                proposal=PROPOSAL, idempotency_key='card'))
            promoted = d.promote(self.db, PromoteTaskDraft(project_id=target.id, draft_id=draft_id,
                revision=card['revision'], idempotency_key='promote'))
        self.db.commit()
        view = WorkspaceDetailOut.model_validate(workspace.detail(self.db, promoted['topic_id']))
        self.assertEqual(view.intake, {'project_id': origin, 'draft_id': draft_id})
        self.assertTrue(view.topic.codex_promoted)
        self.assertEqual(view.topic.current_project_id, target.id)
        self.assertEqual(c.history(self.db, origin, draft_id)['total'], 3)
        with self.assertRaisesRegex(r.ResearchError, 'Reload the topic'):
            projects.assign_draft(self.db, origin, draft_id, move, 'raced')

    def test_partial_start_failure_rolls_back_all_records(self):
        with patch.object(chat, 'enqueue_message', side_effect=r.ResearchError('fixture_failure', 'fixture')):
            with self.assertRaises(r.ResearchError): self.start()
        self.db.rollback()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchProject)), 1)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchTaskDraft)), 0)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(CodexConversation)), 1)

    def test_account_unavailable_does_not_persist_intake(self):
        runtime = self.db.get(CodexRuntime, 1)
        runtime.snapshot = {**runtime.snapshot, 'authenticated': False}; self.db.commit()
        with self.assertRaisesRegex(r.ResearchError, 'Sign in'): self.start()
        self.db.rollback()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchTaskDraft)), 0)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchProject)), 1)

    def test_promotion_once_copies_exact_config_and_waits_for_source_completion(self):
        started, request, turn = self.prepared()
        first = self.promote(request, turn)
        with acting(turn): self.assertEqual(first, d.promote(self.db, request.model_copy(update={'idempotency_key': 'other'})))
        self.db.commit()
        topic = self.db.get(ResearchTopic, first['topic_id'])
        self.assertEqual(topic.creation_context['creation_origin'], 'platform')
        self.assertEqual(topic.creation_context['promoted_task'], PROPOSAL.model_dump(mode='json'))
        config = self.db.get(CodexConfiguration, self.db.get(CodexTurn, first['turn_id']).config_id)
        self.assertEqual((config.model, config.effort, config.timeout_seconds), ('a', 'low', None))
        self.assertIsNone(self.db.get(CodexConversation, topic.id).approved_plan_id)
        self.assertEqual(d.detail(self.db, started['project_id'], started['draft_id'])['handoff_status'], 'waiting')
        self.assertIsNone(chat.claim(self.db))
        chat.finish(self.db, turn.id, 'completed'); self.db.commit()
        self.assertEqual(chat.claim(self.db).id, first['turn_id'])
        self.assertEqual(c.history(self.db, started['project_id'], started['draft_id'])['total'], 2)

    def test_promotion_failure_rolls_back_and_retries(self):
        started, request, turn = self.prepared()
        with acting(turn), patch.object(chat, 'enqueue_message', side_effect=r.ResearchError('fixture_failure', 'fixture')):
            with self.assertRaises(r.ResearchError): d.promote(self.db, request)
        self.db.rollback()
        self.assertIsNone(self.db.get(ResearchTaskDraft, started['draft_id']).topic_id)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ResearchTopic)), 1)
        self.assertTrue(self.promote(request, turn)['topic_id'])

    def test_newer_message_stale_revision_and_changed_config_block_promotion(self):
        started, request, turn = self.prepared()
        with acting(turn):
            with self.assertRaisesRegex(r.ResearchError, 'latest'): d.promote(self.db, request.model_copy(update={'revision': 1}))
        c.message(self.db, started['project_id'], started['draft_id'], DraftMessage(text='Important clarification', config_id=turn.config_id), 'newer')
        self.db.commit()
        with acting(turn):
            with self.assertRaisesRegex(r.ResearchError, 'queued user'): d.promote(self.db, request)
        for pending in self.db.scalars(select(CodexTurn).where(CodexTurn.status == 'queued')): pending.status = 'cancelled'
        c.configuration(self.db, started['project_id'], started['draft_id'], CONFIG.model_copy(update={'effort': 'high'}), 'config')
        self.db.commit()
        with acting(turn):
            with self.assertRaisesRegex(r.ResearchError, 'latest user-selected'): d.promote(self.db, request)

    def test_project_drafts_keep_independent_model_selection(self):
        first = self.start(project_id=self.project_id); second = self.start(project_id=self.project_id)
        c.configuration(self.db, self.project_id, second['draft_id'], CONFIG.model_copy(update={'effort': 'high'}), 'second-config')
        self.db.commit()
        self.assertEqual(c.state(self.db, self.project_id, first['draft_id'])['chat']['config']['effort'], 'low')
        turn = chat.claim(self.db); turn.status = 'running'; self.db.commit()
        with acting(turn):
            d.save_ai(self.db, SaveTaskDraft(project_id=self.project_id, draft_id=first['draft_id'], revision=1, proposal=PROPOSAL, idempotency_key='save'))
            promoted = d.promote(self.db, PromoteTaskDraft(project_id=self.project_id, draft_id=first['draft_id'], revision=2, idempotency_key='promote'))
        self.assertEqual(self.db.get(CodexConfiguration, self.db.get(CodexTurn, promoted['turn_id']).config_id).effort, 'low')

    def test_transferred_topic_uses_current_project_without_losing_origin_history(self):
        started, request, turn = self.prepared(); first = self.promote(request, turn)
        chat.finish(self.db, turn.id, 'completed'); chat.finish(self.db, first['turn_id'], 'completed'); self.db.commit()
        projects.assign(self.db, first['topic_id'], MembershipInput(project_id=self.project_id, previous_project_id=started['project_id']), 'move')
        self.db.get(ResearchProject, started['project_id']).archived_at = chat.now(); self.db.commit()
        config = c.state(self.db, started['project_id'], started['draft_id'])['chat']['config']
        value = c.message(self.db, started['project_id'], started['draft_id'], DraftMessage(text='Continue in new project', config_id=config['id']), 'moved-message')
        self.assertEqual(self.db.get(CodexTurn, value['id']).conversation_id, first['topic_id'])
        self.assertEqual(c.history(self.db, started['project_id'], started['draft_id'])['total'], 3)

    def test_ai_scope_fixed_during_promotion_and_discovery_is_bound(self):
        started, request, turn = self.prepared()
        env = {'QUANT_CODEX_CONVERSATION_ID': started['project_id'], 'QUANT_CODEX_SCOPE_KIND': 'project',
            'QUANT_CODEX_TURN_ID': turn.id, 'QUANT_CODEX_GENERATION': str(turn.generation)}
        with acting(turn), patch.dict(os.environ, env):
            guard(self.db, 'promote_research_task_draft', request.model_dump(mode='json'))
            first = d.promote(self.db, request)
            with self.assertRaises(r.ResearchError): guard(self.db, 'get_research_context', {'topic_id': first['topic_id']})
            with self.assertRaises(r.ResearchError): guard(self.db, 'create_research_topic', {'project_id': started['project_id']})
            with self.assertRaises(r.ResearchError): guard(self.db, 'save_research_task_draft', {'project_id': started['project_id'], 'draft_id': str(uuid4())})
        self.assertNotIn('create_research_topic', PROJECT_TOOLS)
        with self.assertRaises(r.ResearchError): d.promote(self.db, request)

    def test_uncertain_handoff_blocks_later_messages_and_explicit_stop_retry_recovers(self):
        started, request, turn = self.prepared(); first = self.promote(request, turn)
        chat.finish(self.db, turn.id, 'uncertain', 'dispatch_unconfirmed'); self.db.commit()
        follow = c.message(self.db, started['project_id'], started['draft_id'], DraftMessage(text='More context', config_id=turn.config_id), 'follow')
        self.db.commit()
        with self.assertRaisesRegex(r.ResearchError, 'Reconcile'):
            c.control(self.db, started['project_id'], started['draft_id'], DraftControl(action='retry', turn_id=first['turn_id']), 'retry-unknown')
        self.assertIsNone(chat.claim(self.db))
        self.assertEqual(d.detail(self.db, started['project_id'], started['draft_id'])['handoff_error'], 'handoff_uncertain')
        chat.finish(self.db, turn.id, 'interrupted'); self.db.commit()
        retried = c.control(self.db, started['project_id'], started['draft_id'], DraftControl(action='retry', turn_id=first['turn_id']), 'retry')
        self.db.commit()
        self.assertEqual(retried, c.control(self.db, started['project_id'], started['draft_id'], DraftControl(action='retry', turn_id=first['turn_id']), 'retry-other'))
        self.assertEqual(d.detail(self.db, started['project_id'], started['draft_id'])['handoff_status'], 'ready')
        self.assertEqual(chat.claim(self.db).id, retried['id'])
        self.assertEqual(self.db.get(CodexTurn, follow['id']).status, 'queued')

    def test_planning_retry_never_replays_the_internal_prompt_as_user_history(self):
        from src.research.context_schemas import HistoryRead
        from src.research.history import read_research_history
        from src.workers.codex_worker import recent_messages
        started, request, turn = self.prepared()
        first = self.promote(request, turn)
        chat.finish(self.db, turn.id, 'completed')
        self.db.commit()
        initial = chat.claim(self.db)
        chat.finish(self.db, initial.id, 'failed')
        self.db.commit()
        scope = started['project_id'], started['draft_id']
        c.control(self.db, *scope, DraftControl(action='retry', turn_id=first['turn_id']), 'retry')
        self.db.commit()
        retry = chat.claim(self.db)
        self.assertEqual(retry.context_manifest['handoff_source_turn_id'], turn.id)
        retry.assistant_text = 'Visible reply'
        chat.finish(self.db, retry.id, 'completed')
        self.db.commit()
        page = c.history(self.db, *scope)
        self.assertEqual([(item['kind'], item['user_text']) for item in page['items']],
            [('chat', 'Research idea'), ('handoff', ''), ('handoff', '')])
        self.assertEqual(page['items'][-1]['assistant_text'], 'Visible reply')
        # Earlier retries only stored the parent link.
        retry.context_manifest = {'retry_of_turn_id': initial.id}
        follow = c.message(self.db, *scope, DraftMessage(text='More', config_id=retry.config_id), 'follow')
        self.db.commit()
        current = self.db.get(CodexTurn, follow['id'])
        recent = recent_messages(self.db, current)['messages']
        self.assertEqual([row['request'] for row in recent], ['Research idea', '', ''])
        self.assertEqual(recent[-1]['reply'], 'Visible reply')
        cards = read_research_history(self.db, HistoryRead(), current)
        self.assertEqual([row['request_preview'] for row in cards['items']], ['', '', 'Research idea'])
        with self.assertRaisesRegex(r.ResearchError, 'no user request'):
            read_research_history(self.db, HistoryRead(turn_id=retry.id, field='user_text'), current)
        reply = read_research_history(self.db, HistoryRead(turn_id=retry.id, field='assistant_text'), current)
        self.assertEqual(reply['text'], 'Visible reply')

    def test_history_stop_and_events_do_not_include_other_draft(self):
        first = self.start(project_id=self.project_id); other = self.start(project_id=self.project_id)
        chat.event(self.db, self.project_id, 'tool_completed', {'name': 'selected-tool'}, first['turn_id'])
        chat.event(self.db, self.project_id, 'tool_completed', {'name': 'other-tool'}, other['turn_id'])
        self.db.commit()
        self.assertEqual(c.history(self.db, self.project_id, first['draft_id'])['total'], 1)
        c.control(self.db, self.project_id, first['draft_id'], DraftControl(action='stop'), 'stop'); self.db.commit()
        self.assertEqual(self.db.get(CodexTurn, other['turn_id']).status, 'queued')
        async def collect():
            calls = 0
            async def disconnected():
                nonlocal calls
                calls += 1
                return calls > 1
            response = c.events(self.project_id, first['draft_id'], SimpleNamespace(is_disconnected=disconnected))
            return ''.join([item async for item in response.body_iterator])
        with patch.object(c, 'SessionLocal', side_effect=lambda: nullcontext(self.db)), patch.object(c.asyncio, 'sleep', new=AsyncMock()):
            stream = asyncio.run(collect())
        self.assertIn('selected-tool', stream); self.assertNotIn('other-tool', stream)

    def test_remote_continuation_rebuilds_only_bound_research_history(self):
        from src.workers.codex_worker import recent_messages
        first = self.start(project_id=self.project_id); other = self.start(project_id=self.project_id)
        own = self.db.get(CodexTurn, first['turn_id']); own.assistant_text = 'Resolved first task'; own.status = 'completed'
        unrelated = self.db.get(CodexTurn, other['turn_id']); unrelated.assistant_text = 'Unrelated confidential task'; unrelated.status = 'completed'
        self.db.commit()
        value = c.message(self.db, self.project_id, first['draft_id'], DraftMessage(text='Continue', config_id=own.config_id), 'continue')
        self.db.commit()
        history = recent_messages(self.db, self.db.get(CodexTurn, value['id']))
        self.assertEqual([{key: item[key] for key in ('request', 'reply', 'references', 'artifacts')}
            for item in history['messages']], [{'request': 'Research idea', 'reply': 'Resolved first task', 'references': [], 'artifacts': []}])
        self.assertEqual(history['messages'][0]['id'], own.id)
        self.assertFalse(history['truncated'])

    def test_diagnosis_clarification_rebinds_task_and_completed_research_uses_followup(self):
        started, request, turn = self.prepared(PROPOSAL.model_copy(update={'research_kind': 'diagnosis', 'requires_new_computation': False}))
        first = self.promote(request, turn); chat.finish(self.db, turn.id, 'completed'); self.db.commit()
        initial = chat.claim(self.db); self.db.commit()
        task = self.db.get(AITask, initial.ai_task_id)
        self.assertEqual(task.task_type, 'diagnose')
        chat.finish(self.db, initial.id, 'completed'); self.db.commit()
        message = c.message(self.db, started['project_id'], started['draft_id'], DraftMessage(text='My answer', config_id=initial.config_id), 'answer')
        self.db.commit(); next_turn = chat.claim(self.db)
        self.assertEqual(next_turn.id, message['id']); self.assertEqual(next_turn.ai_task_id, task.id)
        self.assertNotEqual(next_turn.task_version, initial.task_version)
        chat.finish(self.db, next_turn.id, 'completed'); self.db.get(ResearchTopic, first['topic_id']).status = 'completed'; self.db.commit()
        with self.assertRaisesRegex(r.ResearchError, 'follow-up'):
            c.message(self.db, started['project_id'], started['draft_id'], DraftMessage(text='Different question', config_id=initial.config_id), 'closed')
        self.db.add(ResearchConclusion(topic_id=first['topic_id'], task_id=task.id, text='Original finding', evidence_refs=[]))
        self.db.commit()
        with self.assertRaisesRegex(r.ResearchError, 'completed independent'):
            self.start(project_id=self.project_id, source_topic_id=first['topic_id'])
        self.db.rollback()
        follow = self.start(source_topic_id=first['topic_id'])
        self.assertNotEqual(follow['project_id'], started['project_id'])
        draft = self.db.get(ResearchTaskDraft, follow['draft_id'])
        self.assertEqual(d.followup_context(self.db, draft)['conclusion']['text'], 'Original finding')
        other = create_project(self.db)
        self.db.commit()
        move_source = MembershipInput(previous_project_id=started['project_id'], project_id=other)
        with self.assertRaisesRegex(r.ResearchError, 'pending'):
            projects.assign(self.db, first['topic_id'], move_source, 'move-source')
        self.db.rollback()
        chat.finish(self.db, follow['turn_id'], 'completed')
        move = MembershipInput(previous_project_id=follow['project_id'], project_id=self.project_id)
        projects.assign_draft(self.db, follow['project_id'], draft.id, move, 'move-followup')
        self.db.commit()
        self.assertEqual(d.followup_context(self.db, draft)['conclusion']['text'], 'Original finding')
        self.assertIsNone(workspace.detail(self.db, first['topic_id'])['topic']['current_project_id'])
        with patch.object(r, 'validate_evidence', side_effect=r.ResearchError('sealed_holdout', 'sealed', 403)):
            self.assertEqual(projects.turn_visibility(self.db, self.db.get(CodexTurn, follow['turn_id'])), 'sealed_holdout')
            replay = projects.assign_draft(self.db, follow['project_id'], draft.id, move, 'move-followup')
            self.assertEqual(replay['handoff_error'], 'sealed_holdout')
        projects.assign(self.db, first['topic_id'], move_source, 'move-source')
        self.db.commit()
        self.assertEqual(projects.turn_visibility(self.db, self.db.get(CodexTurn, follow['turn_id'])), 'wrong_project')
        with self.assertRaisesRegex(r.ResearchError, 'no longer in scope'):
            d.context(self.db, follow['project_id'], draft.id)
        ordinary = self.start(project_id=other, source_topic_id=first['topic_id'])
        self.assertEqual(ordinary['project_id'], other)

    def test_backtest_snapshot_read_discovery_and_later_seal_hides_evidence(self):
        strategy = Strategy(strategy_key='source', name='Source', strategy_type='ma_crossover', params={'signal': {}, 'risk': {}, 'execution': {}}, version=1)
        self.db.add(strategy); self.db.flush()
        run = StrategyRun(strategy_id=strategy.id, strategy_version=1, mode='backtest', status='completed',
            window_start=date(2024, 1, 2), window_end=date(2024, 12, 31),
            config_snapshot={'signal': {'length': 17}, 'risk': {}, 'execution': {}}, summary_metrics={'kernel': {'strategy_revision': 7}})
        self.db.add(run); self.db.commit()
        started = self.start(project_id=self.project_id, subjects=[{'kind': 'backtest', 'id': run.id}])
        draft = d.detail(self.db, started['project_id'], started['draft_id'])
        self.assertEqual(draft['subjects'][0]['strategy_snapshot']['params']['signal']['length'], 17)
        turn = chat.claim(self.db); turn.status = 'running'; self.db.commit()
        with acting(turn):
            self.assertEqual(d.discover(self.db, ResearchDiscovery(project_id=started['project_id'], kind='backtest'))['items'][0]['id'], str(run.id))
            d.read_source(self.db, ResearchSourceRead(project_id=started['project_id'], subject={'kind': 'backtest', 'id': run.id}))
        self.db.commit()
        with patch.object(r, 'guard_window', side_effect=r.ResearchError('sealed_holdout', 'sealed', 403)):
            hidden = d.detail(self.db, started['project_id'], started['draft_id'])
            self.assertEqual(hidden['subjects'][0]['unavailable_reason'], 'sealed_holdout')
            self.assertNotIn('summary', hidden['subjects'][0])
            self.assertEqual(d.list_drafts(self.db, started['project_id'])['total'], 1)
            self.assertEqual(c.history(self.db, started['project_id'], started['draft_id'])['items'][0]['error_code'], 'sealed_holdout')
        d.update(self.db, started['project_id'], started['draft_id'], DraftUpdate(revision=1, proposal=PROPOSAL), 'change-subjects')
        self.db.commit()
        with patch.object(r, 'guard_window', side_effect=r.ResearchError('sealed_holdout', 'sealed', 403)):
            self.assertEqual(c.history(self.db, started['project_id'], started['draft_id'])['items'][0]['error_code'], 'sealed_holdout')


URL = os.environ.get('RESEARCH_INTAKE_TEST_DATABASE_URL', '')
@skipUnless(URL, 'set RESEARCH_INTAKE_TEST_DATABASE_URL to an isolated local quant_research_chat_* database')
class TaskDraftPostgresTests(TestCase):
    @classmethod
    def setUpClass(cls):
        url = make_url(URL)
        if url.host not in {'localhost', '127.0.0.1'} or not url.database.startswith(('quant_research_chat_', 'quant_ai_research_upgrade_')):
            raise RuntimeError('Only the isolated research chat database is allowed')
        cls.engine = create_engine(URL)

    @classmethod
    def tearDownClass(cls): cls.engine.dispose()

    def test_schema_upgrade_preserves_frozen_subjects_and_is_repeatable(self):
        from backend.utils.research_task_draft_schema import apply
        with self.engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.exec_driver_sql('''
                    ALTER TABLE research_task_drafts DROP COLUMN config_id;
                    ALTER TABLE research_task_drafts DROP COLUMN source_topic_id;
                    ALTER TABLE research_task_drafts DROP COLUMN promoted_by_turn_id;
                    ALTER TABLE research_task_drafts RENAME COLUMN topic_id TO confirmed_topic_id;
                    ALTER TABLE research_task_drafts RENAME COLUMN initial_turn_id TO confirmed_turn_id;
                    ALTER TABLE research_task_drafts ADD COLUMN source jsonb NOT NULL DEFAULT '{}';
                    ALTER TABLE research_task_drafts ADD COLUMN baseline_strategy_id uuid REFERENCES strategies(id);
                    ALTER TABLE research_task_drafts DROP COLUMN subjects;
                    UPDATE research_task_drafts SET source='{"type":"strategy","id":"frozen-id","baseline":{"id":"frozen-id","params":{"signal":{"length":17}},"algorithm_revision":7}}',
                        proposal=proposal - 'research_kind' - 'subjects';
                ''')
                before = connection.scalar(text('SELECT count(*) FROM research_task_drafts'))
                apply(connection)
                rows = connection.execute(text('SELECT subjects,proposal,config_id FROM research_task_drafts')).mappings().all()
                for item in rows:
                    self.assertEqual(item['subjects'][0]['strategy_snapshot']['params']['signal']['length'], 17)
                    self.assertEqual(item['proposal']['subjects'], [{'kind': 'strategy', 'id': 'frozen-id'}])
                    self.assertIsNotNone(item['config_id'])
                self.assertEqual(apply(connection)['counts']['research_task_drafts'], before)
            finally: transaction.rollback()

    def test_parallel_start_and_promote_once_and_transaction_rollback(self):
        models = (ResearchProject, ResearchTaskDraft, CodexConversation, CodexConfiguration, CodexTurn)
        payload = StartResearch(text='Fixture automatic intake concurrency', configuration=CONFIG)
        key = str(uuid4())
        with Session(self.engine, expire_on_commit=False) as db:
            db.merge(CodexRuntime(id=1, updated_at=chat.now(), snapshot={'models': chat_fixtures.MODELS, 'authenticated': True})); db.commit()
            before = [db.scalar(select(func.count()).select_from(model)) for model in models]
            with patch.object(chat, 'enqueue_message', side_effect=r.ResearchError('fixture_failure', 'fixture')):
                with self.assertRaises(r.ResearchError): d.start(db, payload, key)
            db.rollback(); self.assertEqual([db.scalar(select(func.count()).select_from(model)) for model in models], before)
        def start(index):
            with Session(self.engine) as db:
                value = d.start(db, payload, key); db.commit(); return value
        with ThreadPoolExecutor(max_workers=4) as pool: starts = list(pool.map(start, range(4)))
        self.assertEqual(len({item['draft_id'] for item in starts}), 1)
        started = starts[0]
        with Session(self.engine, expire_on_commit=False) as db:
            self.assertEqual([db.scalar(select(func.count()).select_from(model)) for model in models], [n + 1 for n in before])
            origin = db.get(CodexTurn, started['turn_id']); origin.status = 'running'; db.commit()
            with acting(origin):
                card = d.save_ai(db, SaveTaskDraft(project_id=started['project_id'], draft_id=started['draft_id'], revision=1, proposal=PROPOSAL, idempotency_key='save'))
            db.commit()
            request = PromoteTaskDraft(project_id=started['project_id'], draft_id=started['draft_id'], revision=card['revision'], idempotency_key='rollback')
            with acting(origin), patch.object(chat, 'enqueue_message', side_effect=r.ResearchError('fixture_failure', 'fixture')):
                with self.assertRaises(r.ResearchError): d.promote(db, request)
            db.rollback(); self.assertIsNone(db.get(ResearchTaskDraft, started['draft_id']).topic_id)
        def promote(index):
            with Session(self.engine) as db:
                with acting(db.get(CodexTurn, started['turn_id'])):
                    result = d.promote(db, request.model_copy(update={'idempotency_key': str(index)}))
                db.commit(); return result
        with ThreadPoolExecutor(max_workers=4) as pool: results = list(pool.map(promote, range(4)))
        self.assertEqual(len({item['topic_id'] for item in results}), 1)
        self.assertEqual(len({item['turn_id'] for item in results}), 1)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(ResearchTopic).where(ResearchTopic.project_id == started['project_id'])), 1)
            chat.finish(db, results[0]['turn_id'], 'cancelled'); chat.finish(db, started['turn_id'], 'completed'); db.commit()
