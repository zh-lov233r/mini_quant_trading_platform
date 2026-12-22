"""Durable dispatch/accounting tests; no model, Docker process or market IO."""
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from backend.tests.link_fixture import link_fixture
from unittest import TestCase
from unittest.mock import patch
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from backend.tests.research_fixtures import create_project
from src.models.tables import Base, ResearchTopic, ResearchPlan, ResearchStep
from src.research import signal_jobs as jobs
from src.research.artifact_runtime import digest
from src.research.budgets import counts_by_plan, plan_budget
from src.research.service import ResearchError


class SignalJobTests(TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.topic = ResearchTopic(project_id=create_project(self.db), research_kind='signal_effectiveness',
            title='Signal research', question='Does the frozen condition predict returns?', status='running')
        self.db.add(self.topic); self.db.flush()
        self.plan = ResearchPlan(topic_id=self.topic.id, revision=1, approved_at=datetime.now(UTC),
            spec={'kind': 'signal_effectiveness', 'directions': ['bullish'], 'statistics': {'replicates': 10000},
                'budget': {'max_prefix_calls': 12, 'max_statistic_cells': 600000, 'max_duration_seconds': 7200}},
            snapshot={'initial_trial_count': 4, 'holdout_reserved': 2, 'verification_reserved': 0,
                'definitions': [{'identity': {}}]})
        self.db.add(self.plan); self.db.flush(); self.topic.current_plan_id = self.plan.id
        self.step = ResearchStep(topic_id=self.topic.id, plan_id=self.plan.id, sequence=1,
            step_type='experiment', executor_type='signal', status='ready')
        self.holdout = ResearchStep(topic_id=self.topic.id, plan_id=self.plan.id, sequence=2,
            step_type='holdout', executor_type='signal', status='pending')
        self.db.add_all([self.step, self.holdout]); self.db.commit()
        self.temporary = tempfile.TemporaryDirectory()
        environment = patch.dict(os.environ, {'QUANT_ENGINEERING_ROOT': self.temporary.name})
        environment.start(); self.addCleanup(environment.stop)

    def tearDown(self):
        self.db.close(); self.engine.dispose(); self.temporary.cleanup()

    def claim(self):
        claimed = jobs.claim(self.db); self.db.commit()
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed[0], self.step.id)
        return claimed[1]

    def test_claim_reserves_prefixes_and_statistics_without_using_holdout_budget(self):
        self.claim()
        attempt = self.step.input_manifest['attempts'][0]
        self.assertEqual(attempt['reserved_prefix_calls'], 4)
        self.assertEqual(attempt['reserved_statistic_cells'], 200000)
        budget = plan_budget(self.db, self.plan)
        self.assertEqual((budget['allocated'], budget['holdout_reserved'], budget['remaining']), (4, 2, 6))
        self.assertIsNone(jobs.claim(self.db))
        # A later attempt cannot consume either a final-stage reserve or more statistic cells.
        self.step.status = 'ready'
        attempt = {**attempt, 'status': 'failed', 'prefix_calls': 8, 'statistic_cells': 500000}
        self.step.input_manifest = {'attempts': [attempt]}; self.db.commit()
        self.assertIsNone(jobs.claim(self.db)); self.db.commit()
        self.assertEqual(self.step.status, 'blocked')
        self.assertEqual(self.step.error_code, 'signal_budget_exceeded')
        self.assertEqual(len(self.step.input_manifest['attempts']), 1)

    def test_unknown_recovery_preserves_reservations_and_explicit_retry_charges_full(self):
        self.claim()
        attempts = jobs._usage(self.step); attempts[0]['prefix_calls'] = 1
        jobs._save_attempt(self.step, attempts); self.db.commit()
        jobs.recover(self.db); self.db.commit()
        self.assertEqual(self.step.error_code, 'signal_execution_uncertain')
        self.assertEqual(plan_budget(self.db, self.plan)['allocated'], 4)
        with patch('src.research.projects.human_only'):
            jobs.retry(self.db, self.topic.id, self.step.id, 'retry'); self.db.commit()
        previous = self.step.input_manifest['attempts'][0]
        self.assertEqual((previous['status'], previous['prefix_calls'], previous['statistic_cells']), ('failed', 4, 200000))
        self.claim()
        self.assertEqual(plan_budget(self.db, self.plan)['allocated'], 8)
        self.assertEqual(len(self.step.input_manifest['attempts']), 2)

    def test_unknown_artifact_retry_refuses_a_still_running_container(self):
        self.plan.snapshot = {**self.plan.snapshot, 'definitions': [{'identity': {'runtime_artifact_id': 'artifact'}}]}
        self.claim(); jobs.recover(self.db); self.db.commit()
        with patch('src.research.projects.human_only'), patch.object(jobs.subprocess, 'run', return_value=SimpleNamespace(stdout='container-id')) as process:
            with self.assertRaisesRegex(ResearchError, 'still running'):
                jobs.retry(self.db, self.topic.id, self.step.id, 'blocked-retry')
        self.db.rollback()
        self.assertEqual(self.step.input_manifest['attempts'][0]['status'], 'uncertain')
        self.assertIn(f'name=^/quant-signal-{self.step.id}$', process.call_args.args[0])

    def test_receipt_recovery_requires_current_attempt_identity(self):
        lease = self.claim()
        root = Path(self.temporary.name, 'signal-studies', self.step.id).resolve(); root.mkdir(parents=True)
        payload = {'dataset_sha256': 'frozen', 'window': {'startDate': '2020-01-01', 'endDate': '2020-01-05'}, 'phase': 'exploratory'}
        (root / 'payload.json').write_text(json.dumps(payload))
        self.step.input_manifest = {**self.step.input_manifest, 'payload_sha256': digest(root / 'payload.json')}
        report = {**payload, 'attempt_id': 'older-attempt', 'usage': {'prefix_calls': 4, 'statistic_cells': 200000}, 'events': []}
        (root / 'result.json').write_text(json.dumps(report)); self.db.commit()
        jobs.recover(self.db); self.db.commit()
        self.assertEqual(self.step.status, 'blocked'); self.assertNotIn('study_result', self.step.output_manifest)
        self.step.status = 'running'; self.topic.status = 'running'
        (root / 'result.json').write_text(json.dumps({**report, 'attempt_id': lease})); self.db.commit()
        jobs.recover(self.db); self.db.commit()
        self.assertEqual(self.step.output_manifest['study_result']['summary']['attempt_id'], lease)
        self.assertEqual(self.step.input_manifest['attempts'][0]['status'], 'completed')
        self.assertEqual(self.step.output_manifest['study_result']['evidence']['sha256'], digest(root / 'result.json'))

    def test_cancellation_preserves_completed_evidence_and_stale_completion_cannot_replace_it(self):
        lease = self.claim()
        self.topic.status = self.step.status = 'cancelled'
        value = {'summary': {'usage': {'prefix_calls': 3, 'statistic_cells': 150000}},
            'evidence': {'sha256': 'receipt', 'uri': f'quant://research-step/{self.step.id}/signals'}}
        jobs.finish(self.db, self.step, lease, value=value); self.db.commit()
        self.assertEqual(self.step.status, 'cancelled')
        self.assertEqual(self.step.output_manifest['study_result'], value)
        self.assertEqual(plan_budget(self.db, self.plan)['allocated'], 3)
        with self.assertRaisesRegex(ResearchError, 'replaced'):
            jobs.finish(self.db, self.step, 'stale', value={'summary': {'usage': {}}, 'evidence': {}})
        self.assertEqual(self.step.output_manifest['study_result'], value)

    def test_step_only_cancel_cannot_become_retryable_after_worker_error(self):
        from src.research import service
        lease = self.claim()
        service.cancel(self.db, self.topic.id, 'step', self.step.id, 'cancel-step'); self.db.commit()
        jobs.finish(self.db, self.step, lease, error=ResearchError('signal_cancelled', 'Stopped'))
        self.db.commit()
        self.assertEqual((self.topic.status, self.step.status), ('waiting_user', 'cancelled'))
        self.assertEqual(self.step.input_manifest['attempts'][-1]['status'], 'cancelled')
        with self.assertRaisesRegex(ResearchError, 'blocked current'):
            jobs.retry(self.db, self.topic.id, self.step.id, 'retry-cancelled')

    def publish_facts(self):
        lease = self.claim()
        window = {'startDate': '2020-01-01', 'endDate': '2020-01-05'}
        self.plan.spec = {**self.plan.spec, 'window': window}
        root = Path(self.temporary.name, 'signal-studies', self.step.id).resolve(); root.mkdir(parents=True)
        report = {'kind': 'signal_effectiveness', 'attempt_id': lease, 'phase': 'exploratory',
            'window': window, 'dataset_sha256': 'frozen', 'definitions': [{'key': 'test'}],
            'statistics': {'hypotheses': [{'key': 'test:bullish:1', 'direction': 'bullish'}]},
            'events': [{'instrument_id': i, 'definition_key': 'test', 'direction': 'bullish',
                'labels': {'1': {'excess': .1}}} for i in range(3)],
            'usage': {'prefix_calls': 4, 'statistic_cells': 200000}}
        path = root / 'result.json'; path.write_text(json.dumps(report))
        jobs.finish(self.db, self.step, lease, value={'summary': {key: value for key, value in report.items() if key != 'events'},
            'evidence': {'path': str(path), 'sha256': digest(path)}})
        self.db.commit()
        return path, report

    def test_published_facts_are_paged_without_paths_after_cancellation(self):
        from src.research.signal_execution import read_evidence
        self.publish_facts()
        self.topic.status = self.step.status = 'cancelled'; self.db.commit()
        page = read_evidence(self.db, self.topic.id, self.step.id, offset=1, limit=1)
        self.assertEqual((page['offset'], page['limit'], page['total'], page['next_offset']), (1, 1, 3, 2))
        self.assertEqual([item['instrument_id'] for item in page['items']], [1])
        self.assertEqual(page['summary']['statistics']['hypotheses'][0]['all_events']['count'], 3)
        self.assertEqual(set(page), {'offset', 'limit', 'total', 'next_offset', 'items', 'summary', 'sha256'})
        self.assertNotIn(self.temporary.name, json.dumps(page))
        self.assertIsNone(read_evidence(self.db, self.topic.id, self.step.id, 3, 1)['next_offset'])

    def test_fact_reads_reject_ownership_seals_tampering_and_symlinks(self):
        from src.research.signal_execution import read_evidence
        path, report = self.publish_facts()
        with self.assertRaisesRegex(ResearchError, 'this topic'):
            read_evidence(self.db, 'other-topic', self.step.id)
        with self.assertRaisesRegex(ResearchError, 'between 1 and 100'):
            read_evidence(self.db, self.topic.id, self.step.id, limit=101)
        with patch('src.research.service.guard_window', side_effect=ResearchError('sealed_holdout', 'sealed', 403)):
            with self.assertRaisesRegex(ResearchError, 'sealed'):
                read_evidence(self.db, self.topic.id, self.step.id)
        path.write_text(json.dumps({**report, 'events': []}))
        with self.assertRaisesRegex(ResearchError, 'checksum'):
            read_evidence(self.db, self.topic.id, self.step.id)
        path.unlink(); outside = Path(self.temporary.name, 'outside.json'); outside.write_text(json.dumps(report))
        link_fixture(path, outside)
        with self.assertRaisesRegex(ResearchError, 'managed location'):
            read_evidence(self.db, self.topic.id, self.step.id)

    def test_signal_evidence_citations_require_published_owned_canonical_uri(self):
        from src.research import service, projects
        uri = f'quant://research-step/{self.step.id}/signals'
        with self.assertRaisesRegex(ResearchError, 'belong'):
            service.validate_evidence(self.db, self.topic.id, [uri])
        self.publish_facts()
        service.validate_evidence(self.db, self.topic.id, [uri])
        value = projects.read_evidence(self.db, self.topic.project_id, uri)
        self.assertEqual(value['total'], 3)
        for invalid in [uri + '?limit=1', f'quant://research-step/{self.holdout.id}/signals']:
            with self.assertRaises(ResearchError):
                service.validate_evidence(self.db, self.topic.id, [invalid])
        with self.assertRaises(ResearchError):
            projects.read_evidence(self.db, create_project(self.db), uri)
        with patch('src.research.service.guard_window', side_effect=ResearchError('sealed_holdout', 'sealed', 403)):
            with self.assertRaisesRegex(ResearchError, 'sealed'):
                service.validate_evidence(self.db, self.topic.id, [uri])
