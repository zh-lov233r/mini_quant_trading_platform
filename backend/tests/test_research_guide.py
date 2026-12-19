"""The UI guide follows saved lifecycle state without granting execution authority."""
from datetime import UTC, datetime, timedelta
from unittest import TestCase
from sqlalchemy import select
from backend.tests import test_research_controller as fixtures
from src.models.tables import ResearchTopic, ResearchPlan, ExperimentCandidate, ExperimentTrial, ResearchStep
from src.research import guide, workspace, workbench
from src.research.engineering_models import EngineeringRun



class GuideProjectionTests(TestCase):
    def project(self, **values):
        defaults = dict(status='planning', phase='planning', approved=False, ai_state='idle',
            engineering=None, candidates=[], candidate_count=0, outcomes={'total': 0, 'pending_integration': 0, 'integrated': 0})
        return guide.project(**(defaults | values))

    def test_pause_failure_and_uncertain_remain_in_their_actual_stage(self):
        for phase, approved, expected in [('planning', False, 'planning'), ('approval', False, 'approval'), ('analysis', True, 'execution')]:
            for ai, action in [('paused','resume_ai'), ('uncertain','reconcile_ai'), ('blocked','resolve_blocker')]:
                with self.subTest(phase=phase, ai=ai):
                    result = self.project(phase=phase, approved=approved, ai_state=ai)
                    self.assertEqual((result['stage'], result['primary_action']), (expected, action))

    def test_engineering_draft_requires_approval_and_running_requires_no_resolution(self):
        for status, stage, action in [('draft','approval','review_engineering'), ('queued','execution','view_progress'),
                ('developing','execution','view_progress'), ('validating','execution','view_progress'),
                ('failed','execution','resolve_blocker'), ('uncertain','execution','resolve_blocker')]:
            result = self.project(engineering={'id':'e','status':status,'revision':1,'error_message':None}, ai_state='unconfigured')
            self.assertEqual((result['stage'],result['primary_action']), (stage,action))

    def test_new_revision_is_not_hidden_by_an_old_failed_engineering_run(self):
        engine = {'id':'e','status':'failed','revision':1,'error_message':'failed'}
        self.assertEqual(self.project(phase='approval',engineering=engine)['stage'], 'approval')
        self.assertEqual(self.project(phase='revision',engineering=engine)['stage'], 'planning')
        self.assertEqual(self.project(phase='revision',engineering={**engine,'status':'developing'})['stage'], 'execution')

    def test_conclusion_does_not_require_adoption_and_verification_is_a_separate_stage(self):
        plain = self.project(status='completed', phase='completed')
        self.assertEqual((plain['stage'],plain['notice']), ('conclusion','concluded'))
        for state, stage, notice in [('not_verified','conclusion','review_candidates'),('queued','adoption','verifying'),
                ('failed','adoption','verification_failed'),('verified','adoption','ready_to_adopt')]:
            result = self.project(status='completed', candidates=[{'status':state}], candidate_count=1)
            self.assertEqual((result['stage'],result['notice']), (stage,notice))
        saved = self.project(status='completed', outcomes={'total':1,'pending_integration':1,'integrated':0})
        self.assertEqual((saved['stage'],saved['notice'],saved['primary_action']), ('adoption','pending_integration','view_outcomes'))
        verifying = self.project(status='completed', candidates=[{'status':'queued'}],candidate_count=1,outcomes={'total':1,'pending_integration':1,'integrated':0})
        self.assertEqual(verifying['notice'], 'verifying')


class GuideDatabaseTests(TestCase):
    setUp = fixtures.ResearchControllerTests.setUp
    tearDown = fixtures.ResearchControllerTests.tearDown
    save = fixtures.ResearchControllerTests.save
    start = fixtures.ResearchControllerTests.start
    finish_round = fixtures.ResearchControllerTests.finish_round

    def test_engineering_activity_is_projected_and_superseded_runs_do_not_block(self):
        topic = self.db.get(ResearchTopic, self.topic['id'])
        run = EngineeringRun(topic_id=topic.id, revision=1, status='draft', spec={})
        self.db.add(run); self.db.commit()
        for status, attention, progressing in [('draft',True,False),('developing',False,True),('failed',True,False)]:
            run.status = status; self.db.commit()
            summary = workspace.summaries(self.db, [topic], include_candidates=True)[topic.id]
            self.assertEqual((summary['needs_attention'],summary['progressing']), (attention,progressing))
            self.assertEqual(summary['next_action'], summary['guide']['primary_action'])
            counts = workbench.project_counts(self.db, [topic.project_id])[topic.project_id]
            self.assertEqual(counts['attention_count'], int(attention))
        run.created_at = datetime.now(UTC) - timedelta(days=1); self.db.commit()
        self.save()
        summary = workspace.summaries(self.db, [topic], include_candidates=True)[topic.id]
        self.assertIsNone(summary['guide']['engineering'])
        self.assertEqual(summary['guide']['stage'], 'approval')

    def test_candidates_require_current_visible_evidence_and_frozen_holdout(self):
        step = self.start(); self.finish_round(step)
        topic = self.db.get(ResearchTopic, self.topic['id']); topic.status='completed'; self.db.commit()
        summary = workspace.summaries(self.db, [topic], include_candidates=True)[topic.id]
        self.assertEqual(len(summary['guide']['candidates']),1)
        candidate = self.db.scalar(select(ExperimentCandidate))
        candidate.is_baseline = True; self.db.commit()
        self.assertEqual(workspace.summaries(self.db,[topic], include_candidates=True)[topic.id]['guide']['candidates'], [])
        candidate.is_baseline = False
        plan = self.db.get(ResearchPlan, topic.current_plan_id)
        plan.spec = {**plan.spec, 'sealed_holdout': {'startDate':'2025-01-01','endDate':'2025-06-30'}}
        holdout = ResearchStep(topic_id=topic.id, plan_id=plan.id, sequence=2, step_type='holdout',executor_type='quant',status='pending')
        self.db.add(holdout); self.db.commit()
        self.assertEqual(workspace.summaries(self.db,[topic], include_candidates=True)[topic.id]['guide']['candidates'], [])
        holdout.status='completed';holdout.output_manifest={'champion_hash':candidate.params_hash,'opened_at':datetime.now(UTC).isoformat()};self.db.commit()
        self.assertEqual(len(workspace.summaries(self.db,[topic], include_candidates=True)[topic.id]['guide']['candidates']),1)
        # A separate unopened holdout overlapping these samples blocks discovery too.
        holdout.output_manifest={};plan.spec={**plan.spec,'sealed_holdout':plan.spec['out_of_sample']};self.db.commit()
        self.assertEqual(workspace.summaries(self.db,[topic], include_candidates=True)[topic.id]['guide']['candidates'], [])

    def test_candidate_preview_is_bounded_and_project_rows_keep_only_counts(self):
        step = self.start(); self.finish_round(step)
        topic = self.db.get(ResearchTopic, self.topic['id']); topic.status='completed'
        existing = self.db.scalar(select(ExperimentCandidate))
        trial = self.db.scalar(select(ExperimentTrial).where(ExperimentTrial.sample_kind=='out_of_sample',ExperimentTrial.cost_scenario=='base'))
        for number in range(1,25):
            candidate = ExperimentCandidate(experiment_id=existing.experiment_id,round_id=existing.round_id,ordinal=number,
                params_hash=f'candidate-{number}',aggregate_metrics={'verification':{'status':'running'}} if number==24 else {})
            self.db.add(candidate);self.db.flush()
            self.db.add(ExperimentTrial(experiment_id=existing.experiment_id,candidate_id=candidate.id,ordinal=100+number,
                trial_key=f'preview-{number}',params_hash=candidate.params_hash,status='completed',sample_kind='out_of_sample',
                cost_scenario='base',window_start=trial.window_start,window_end=trial.window_end))
        self.db.commit()
        summary=workspace.summaries(self.db,[topic],include_candidates=True)[topic.id]
        self.assertEqual(summary['guide']['candidate_count'],25)
        self.assertEqual(len(summary['guide']['candidates']),20)
        self.assertEqual(summary['guide']['candidates'][0]['status'],'running')
        self.assertEqual(summary['guide']['notice'],'verifying')
        row=workspace.summaries(self.db,[topic])[topic.id]
        self.assertEqual(row['guide']['candidate_count'],25)
        self.assertEqual(row['guide']['candidates'],[])
        self.assertTrue(row['progressing'])
