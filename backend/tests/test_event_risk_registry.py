from datetime import date
import os
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from src.codex.scope import actor
from src.codex.security import open_session
from src.core.db import get_db
from src.event_risk import api, schemas as s, service
from src.event_risk.models import EventRiskCoverage, EventRiskEvent, EventRiskOperation, EventRiskRevision
from src.models.tables import Base, Instrument
from backend.utils import event_risk_schema


def event_payload(identity=1, **overrides):
    return s.EventCreate(instrument_id=identity, event_type='clinical_result', title='Phase 3 result',
        earliest_date='2025-12-01', latest_date='2025-12-31', date_precision='month',
        source_url='https://issuer.example/news/expected-results', source_authority='issuer',
        source_published_at='2025-11-06T21:05:00Z', source_excerpt='Results expected in December 2025.', **overrides)


def approval():
    return s.EventRiskReview(decision='approve', expected_status='pending_review', reason='Verified official historical source and complete date range')


class RegistryTests(TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine, tables=[Instrument.__table__, EventRiskEvent.__table__, EventRiskRevision.__table__, EventRiskCoverage.__table__, EventRiskOperation.__table__])
        self.db = Session(self.engine)
        self.db.add_all([Instrument(id=i, share_class_figi=f'TEST{i}', exchange='XNAS', ticker_canonical=f'TEST{i}') for i in (1, 2, 3)])
        self.db.flush()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def approve_event(self, detail, revision=1):
        token = actor.set({'human': True})
        try:
            return service.review_event(self.db, detail['event_id'], revision, approval(), str(uuid4()))
        finally:
            actor.reset(token)

    def coverage(self, identity=1, start='2025-01-01', end='2025-12-31'):
        source = s.Source.model_validate(event_payload().model_dump(include=set(s.Source.model_fields)))
        payload = s.CoverageCreate(instrument_id=identity, date_start=start, date_end=end, sources=[source], note='Official issuer and regulator archive reviewed for both event types over the full window')
        record = service.create_coverage(self.db, payload, str(uuid4()))
        token = actor.set({'human': True})
        try:
            return service.review_coverage(self.db, record['id'], approval(), str(uuid4()))
        finally:
            actor.reset(token)

    def test_source_date_precision_and_actual_confirmation_are_validated(self):
        base = event_payload().model_dump()
        for update in ({'date_precision': 'day'}, {'earliest_date': '2025-12-10'}, {'date_precision': 'quarter'}, {'source_published_at': '2025-11-06T21:05:00'}, {'source_published_at': '2999-11-06T21:05:00Z'}, {'source_url': 'file:///tmp/secret'}, {'lifecycle': 'resolved', 'actual_date': '2025-12-11'}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                s.EventCreate.model_validate({**base, **update})

    def test_event_registration_does_not_claim_complete_coverage_or_auto_approve(self):
        detail = service.create(self.db, event_payload(), 'create')
        self.assertEqual(detail['revisions'][0]['status'], 'pending_review')
        self.approve_event(detail)
        summary = service.coverage(self.db, [1], date(2025, 1, 1), date(2025, 12, 31))
        self.assertEqual(summary['items'][0]['state'], 'unknown')
        self.assertEqual(summary['items'][0]['event_count'], 1)
        with self.assertRaisesRegex(service.EventRiskError, 'unknown for 1 of 1'):
            service.freeze_snapshot(self.db, [1], date(2025, 1, 1), date(2025, 12, 31))

    def test_coverage_distinguishes_unknown_no_event_and_known_event_and_contiguous_ranges(self):
        self.approve_event(service.create(self.db, event_payload(), 'create'))
        self.coverage(1, end='2025-06-30')
        self.coverage(1, start='2025-07-01')
        self.coverage(2)
        summary = service.coverage(self.db, [1, 2, 3], date(2025, 1, 1), date(2025, 12, 31))
        self.assertEqual([row['state'] for row in summary['items']], ['known_events', 'covered_no_event', 'unknown'])
        self.assertEqual(summary['counts'], {'unknown': 1, 'known_events': 1, 'covered_no_event': 1})
        self.assertEqual(summary['unknown_instrument_ids'], [3])
        self.assertFalse(summary['qualified'])

    def test_snapshot_keeps_historical_revision_not_backfilled_actual_result(self):
        detail = service.create(self.db, event_payload(), 'create')
        self.approve_event(detail)
        content = event_payload().model_dump(exclude={'instrument_id', 'event_type'})
        edited = service.edit(self.db, detail['event_id'], s.EventEdit(**{**content, 'earliest_date': '2025-12-11', 'latest_date': '2025-12-11', 'date_precision': 'day', 'lifecycle': 'resolved', 'actual_date': '2025-12-11', 'source_published_at': '2025-12-11T12:00:00Z', 'expected_revision': 1}), 'edit')
        self.approve_event(edited, 2)
        self.coverage()
        snapshot = service.freeze_snapshot(self.db, [1], date(2025, 1, 1), date(2025, 12, 31))
        self.assertEqual([event['earliest_date'] for event in snapshot['events']], ['2025-12-01', '2025-12-11'])
        self.assertEqual([event['source_published_at'] for event in snapshot['events']], ['2025-11-06T21:05:00+00:00', '2025-12-11T12:00:00+00:00'])
        self.assertTrue(all(event['reviewed_at'] > event['source_published_at'] for event in snapshot['events']))
        prior = service.freeze_snapshot(self.db, [1], date(2025, 11, 1), date(2025, 11, 30))
        self.assertEqual(len(prior['events']), 1)
        self.assertEqual(prior['events'][0]['latest_date'], '2025-12-31')
        self.assertEqual(snapshot, service.freeze_snapshot(self.db, [1, 1], date(2025, 1, 1), date(2025, 12, 31)))
        self.assertEqual(snapshot['sha256'], service.digest({key: value for key, value in snapshot.items() if key != 'sha256'}))
        token = actor.set({'human': True})
        try:
            service.review_event(self.db, detail['event_id'], 2, s.EventRiskReview(decision='withdraw', expected_status='approved', reason='Evidence retracted'), 'withdraw')
        finally:
            actor.reset(token)
        updated = service.freeze_snapshot(self.db, [1], date(2025, 1, 1), date(2025, 12, 31))
        self.assertEqual(len(updated['events']), 1)
        self.assertEqual(len(snapshot['events']), 2)

    def test_idempotency_conflicts_revision_conflicts_and_review_authority(self):
        first = service.create(self.db, event_payload(), 'same')
        self.assertEqual(first, service.create(self.db, event_payload(), 'same'))
        with self.assertRaisesRegex(service.EventRiskError, 'different arguments'):
            service.create(self.db, event_payload(identity=2), 'same')
        with self.assertRaisesRegex(service.EventRiskError, 'browser confirmation'):
            service.review_event(self.db, first['event_id'], 1, approval(), 'forbidden')
        edit = s.EventEdit(**event_payload().model_dump(exclude={'instrument_id', 'event_type'}), expected_revision=1)
        service.edit(self.db, first['event_id'], edit, 'first-edit')
        with self.assertRaisesRegex(service.EventRiskError, 'reload before saving'):
            service.edit(self.db, first['event_id'], edit, 'second-edit')

    def test_withdrawn_coverage_stops_new_snapshots_and_conflicting_reviews_fail(self):
        record = self.coverage()
        original = service.freeze_snapshot(self.db, [1], date(2025, 1, 1), date(2025, 12, 31))
        token = actor.set({'human': True})
        try:
            with self.assertRaisesRegex(service.EventRiskError, 'Review status changed'):
                service.review_coverage(self.db, record['id'], approval(), 'stale-review')
            withdrawn = service.review_coverage(self.db, record['id'], s.EventRiskReview(decision='withdraw', expected_status='approved', reason='Coverage evidence incomplete'), 'withdraw-coverage')
        finally:
            actor.reset(token)
        self.assertEqual(withdrawn['reviewed_at'], record['reviewed_at'])
        self.assertIsNotNone(withdrawn['withdrawn_at'])
        self.assertTrue(original['coverage']['qualified'])
        with self.assertRaises(service.EventRiskError):
            service.freeze_snapshot(self.db, [1], date(2025, 1, 1), date(2025, 12, 31))

    def test_unreviewed_new_revision_does_not_change_reviewed_snapshot(self):
        detail = service.create(self.db, event_payload(), 'create')
        s.EventDetailOut.model_validate(detail)
        self.approve_event(detail)
        s.EventRiskCoverageOut.model_validate(self.coverage())
        original = service.freeze_snapshot(self.db, [1], date(2025, 1, 1), date(2025, 12, 31))
        content = event_payload().model_dump(exclude={'instrument_id', 'event_type'})
        service.edit(self.db, detail['event_id'], s.EventEdit(**{**content, 'title': 'Pending revised notice', 'expected_revision': 1}), 'pending-edit')
        self.assertEqual(original, service.freeze_snapshot(self.db, [1], date(2025, 1, 1), date(2025, 12, 31)))

    def test_import_is_one_transaction_and_only_creates_pending_drafts(self):
        result = service.import_events(self.db, s.EventImport(events=[event_payload(1), event_payload(2)]), 'batch')
        self.assertEqual(len(result), 2)
        self.assertTrue(all(item['revisions'][0]['status'] == 'pending_review' for item in result))
        self.assertEqual(len(service.list_events(self.db, limit=1)['items']), 1)
        self.assertEqual(service.list_events(self.db, limit=1)['total'], 2)
        self.assertEqual(service.list_events(self.db, q='test2')['total'], 1)
        self.assertEqual(service.list_events(self.db, q='Phase 3')['total'], 2)
        self.assertEqual(service.list_events(self.db, q='%')['total'], 0)
        self.assertEqual(service.list_events(self.db, event_type='regulatory_decision')['total'], 0)
        with self.assertRaisesRegex(service.EventRiskError, 'existing instrument'):
            service.import_events(self.db, s.EventImport(events=[event_payload(1), event_payload(999)]), 'invalid-batch')
        self.db.rollback()

    def test_browser_session_csrf_and_human_identity_are_required_for_review(self):
        app = FastAPI()
        app.include_router(api.router)
        app.post('/api/research/browser-session')(open_session)
        app.dependency_overrides[api.require_schema] = lambda: None
        app.dependency_overrides[get_db] = lambda: Mock()
        client = TestClient(app)
        client.headers.update({'Origin': 'http://localhost:3000', 'Idempotency-Key': 'browser-review'})
        path = f'/api/event-risk/events/{uuid4()}/revisions/1/review'
        with patch('src.codex.security.secret', return_value=b'event-risk-test'):
            self.assertEqual(client.post(path, json=approval().model_dump()).status_code, 401)
            csrf = client.post('/api/research/browser-session').json()['csrf_token']
            self.assertEqual(client.post(path, json=approval().model_dump()).status_code, 403)
            client.headers['x-research-csrf'] = csrf
            def reviewed(*args):
                self.assertEqual(actor.get(), {'human': True})
                return {'event_id': str(uuid4()), 'current_revision': 1, 'revisions': []}
            with patch.object(service, 'review_event', side_effect=reviewed):
                self.assertEqual(client.post(path, json=approval().model_dump()).status_code, 200)
            self.assertIsNone(actor.get())

    def test_generated_sql_matches_maintained_file(self):
        path = Path(__file__).resolve().parents[1] / 'utils' / 'event_risk.sql'
        self.assertEqual(path.read_text(), event_risk_schema.ddl())


@skipUnless(os.environ.get('EVENT_RISK_TEST_DATABASE_URL'), 'Set EVENT_RISK_TEST_DATABASE_URL to a fresh isolated PostgreSQL database')
class RegistryPostgresTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(os.environ['EVENT_RISK_TEST_DATABASE_URL'])
        with cls.engine.begin() as connection:
            cls.database = connection.scalar(text('SELECT current_database()'))
            if not cls.database.startswith('quant_event_risk_test_') or cls.engine.url.host not in {'localhost', '127.0.0.1'}:
                raise RuntimeError('Event risk integration tests require a named local isolated database')
            Instrument.__table__.create(connection, checkfirst=True)
            event_risk_schema.apply_upgrade(connection, cls.database)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def test_idempotent_schema_exact_target_and_immutable_content(self):
        with self.engine.begin() as connection:
            before = event_risk_schema.preflight(connection, self.database)
            event_risk_schema.apply_upgrade(connection, self.database)
            self.assertEqual(before, event_risk_schema.preflight(connection, self.database))
            with self.assertRaisesRegex(ValueError, 'reviewed'):
                event_risk_schema.preflight(connection, 'hzy')
        with self.engine.connect() as connection:
            transaction = connection.begin()
            db = Session(connection)
            instrument = Instrument(share_class_figi='TEST-' + str(uuid4()), exchange='XNAS', ticker_canonical='TEST')
            db.add(instrument)
            db.flush()
            created = service.create(db, event_payload(instrument.id), 'isolated-create')
            with db.begin_nested():
                token = actor.set({'human': True})
                try:
                    service.review_event(db, created['event_id'], 1, approval(), 'isolated-review')
                finally:
                    actor.reset(token)
            record_id = created['revisions'][0]['id']
            snapshot = service.freeze_snapshot(db, [instrument.id], date(2025, 1, 1), date(2025, 12, 31), require_coverage=False)
            self.assertEqual(snapshot['events'][0]['earliest_date'], '2025-12-01')
            self.assertEqual(snapshot['events'][0]['source_published_at'], '2025-11-06T21:05:00+00:00')
            for statement in ('UPDATE event_risk_revisions SET earliest_date = DATE \'2025-12-11\' WHERE id=:id', 'DELETE FROM event_risk_revisions WHERE id=:id'):
                with self.assertRaises(DBAPIError):
                    with db.begin_nested():
                        db.execute(text(statement), {'id': record_id})
            self.assertEqual(db.get(EventRiskRevision, record_id).earliest_date, date(2025, 12, 1))
            db.close()
            transaction.rollback()
