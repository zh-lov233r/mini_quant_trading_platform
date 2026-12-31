"""Version transitions through the HTTP boundary without native or broker side effects."""
from copy import deepcopy
from datetime import date
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import quant_kernel
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from src.api import strategies
from src.codex.security import require_browser
from src.core.db import get_db
from src.models.tables import Base, BacktestJob, SignalScanPlan, Strategy, StrategyRun
from src.services import native_replay
from src.services.strategy_merge_advice import Advice
from src.services.strategy_registry import build_strategy_catalog
from src.services.strategy_service import create_independent_strategy


class StrategyJournalTests(TestCase):
    def setUp(self):
        engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.db = self.enterContext(Session(engine, autoflush=False, expire_on_commit=False))
        self.app = FastAPI()
        self.app.include_router(strategies.router)
        self.app.dependency_overrides[get_db] = lambda: self.db
        self.app.dependency_overrides[require_browser] = lambda: None
        self.client = self.enterContext(TestClient(self.app))
        self.parent = self.create('mean_reversion')
        self.v1 = str(self.parent.id)
        self.enterContext(patch.object(native_replay, "guard_replay_windows"))
        self.archive = self.enterContext(patch.object(native_replay, "verify_archive"))

    def create(self, kind):
        entry = next(i for i in build_strategy_catalog() if i['strategy_type'] == kind)
        return create_independent_strategy(self.db, name=uuid4().hex, strategy_type=kind,
            params=deepcopy(entry['defaults']), description=None, idempotency_key=uuid4().hex)

    def post(self, target, action, body, status=200, *, key=None):
        response = self.client.post(f'/api/strategies/{target}/{action}', json=body,
                                    headers={'Idempotency-Key': key or uuid4().hex})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def history(self, identity):
        r = self.client.get(f'/api/strategies/{identity}/history')
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def verify(self, identity, *, matched=True):
        target = self.db.get(Strategy, UUID(identity))
        run = StrategyRun(strategy_id=target.id, strategy_version=target.version, status='completed',
            mode='backtest', config_snapshot=deepcopy(target.params),
            window_start=date(2025, 1, 2), window_end=date(2025, 3, 3),
            summary_metrics={'strategy_type': target.strategy_type, 'replay_manifest': '1' * 64})
        self.db.add(run)
        self.db.flush()
        self.db.add(BacktestJob(run_id=run.id, source='manual', status='completed'))
        self.db.commit()
        result = dict(replay_id=str(uuid4()), source_run_id=str(run.id), matched=matched,
            first_difference=None if matched else 'signals[0]', algorithm_revision=target.algorithm_revision,
            binary_sha256=quant_kernel.BINARY_SHA256)
        with patch.object(native_replay, 'replay_run', return_value=result) as replay:
            for _ in range(2):
                self.assertEqual(self.post(identity, 'verify', {'run_id': str(run.id)}, key=str(run.id)), result)
            replay.assert_called_once()
        return run

    def test_legacy_drafts_do_not_relabel_or_switch_the_source(self):
        for old in (None, 11):
            source = self.create('support_resistance')
            source.params = {**source.params, 'signal': {**source.params['signal'], 'min_line_span_sessions': 8}}
            source.algorithm_revision = old
            source.is_current = True
            self.db.commit()
            key = uuid4().hex
            body = {'message': 'Use installed rules'}
            upgraded = self.post(source.id, 'upgrade', body, key=key)
            self.assertEqual(upgraded, self.post(source.id, 'upgrade', body, key=key))
            self.post(source.id, 'upgrade', {'message': 'different'}, 409, key=key)
            self.assertEqual((upgraded['version'], upgraded['algorithm_revision']), (2, 13))
            self.assertNotIn('min_line_span_sessions', upgraded['params']['signal'])
            history = self.history(upgraded['id'])
            self.assertEqual(history['versions'][0]['params']['signal']['min_line_span_sessions'], 8)
            self.assertEqual(history['current_id'], str(source.id))
            self.assertEqual(history['versions'][0]['algorithm_revision'], old)
            self.assertFalse(history['verified_ids'] or history['refs'])

    @patch("src.services.strategy_service.load_feature_support",
           return_value={"trend": {"ema_windows": [15], "sma_windows": [200]}})
    def test_trend_upgrade_removes_unused_signal_only_in_the_proposed_draft(self, _support):
        source = self.create('trend')
        source.params = {**source.params, 'signal': {**source.params['signal'], 'atr_multiplier': 8},
                         'risk': {**source.params['risk'], 'stop_loss_atr': 1.25}}
        source.algorithm_revision = 1
        self.db.commit()
        rejected = self.post(source.id, 'upgrade', {'message': 'Edited', 'params': source.params}, 422)
        self.assertIn('atr_multiplier', rejected['detail'])
        draft = self.post(source.id, 'upgrade', {'message': 'Use installed rules'})
        self.assertEqual((draft['algorithm_revision'], draft['status'], draft['is_current']), (2, 'draft', False))
        self.assertNotIn('atr_multiplier', draft['params']['signal'])
        self.assertEqual(draft['params']['risk']['stop_loss_atr'], 1.25)
        self.assertEqual(self.history(draft['id'])['versions'][0]['params']['signal']['atr_multiplier'], 8)

    def test_browser_and_evidence_required_and_rechecked(self):
        del self.app.dependency_overrides[require_browser]
        body = {'message': 'admit', 'expected_main_id': None}
        self.post(self.v1, 'admit', body, 403)
        self.app.dependency_overrides[require_browser] = lambda: None
        self.verify(self.v1, matched=False)
        self.post(self.v1, 'admit', body, 409)
        run = self.verify(self.v1)
        self.archive.side_effect = ValueError('replay_blob_missing')
        self.post(self.v1, 'admit', body, 422)
        self.archive.side_effect = None
        run.summary_metrics = {**run.summary_metrics, 'cost_model': {'commission_min': 99}}
        self.db.commit()
        self.post(self.v1, 'admit', body, 409)
        self.assertFalse(self.history(self.v1)['refs'])

    def test_merge_requires_resolutions_and_fresh_evidence_publish_requires_fresh_preview(self):
        self.post(self.v1, 'refs', {'kind': 'branch', 'name': 'main'}, 409)
        for name in ('filters', 'hold'):
            self.post(self.v1, 'refs', {'kind': 'branch', 'name': name})
        params = deepcopy(self.parent.params)
        params['risk']['stop_loss_pct'] = .06
        params['signal']['lookback_window'] = 10
        body = {'params': params, 'branch': 'filters'}
        left = self.post(self.v1, 'versions', body, 201)['id']
        self.post(self.v1, 'versions', body, 409)
        params = deepcopy(self.parent.params)
        params['risk'].update(stop_loss_pct=.05, max_holding_days=10)
        right = self.post(self.v1, 'versions', {'params': params, 'branch': 'hold'}, 201)['id']
        self.verify(left)
        self.post(left, 'admit', {'message': 'first', 'expected_main_id': None})
        self.verify(right)
        self.post(right, 'admit', {'message': 'diverged', 'expected_main_id': left}, 409)
        path = '/risk/stop_loss_pct'
        with patch('src.services.strategy_merge_advice._suggest',
                   return_value=[Advice(path=path, suggestion='ours', reason='Keep the main value')]):
            preview = self.post(left, 'merge-preview', {'branch': 'hold', 'ai': True})
        self.assertEqual(preview['conflicts'][0]['suggestion'], 'ours')
        self.assertEqual(preview['base_id'], self.v1)
        merge = dict(branch='hold', base_id=self.v1, source_id=right, choices={}, message='both')
        self.post(left, 'merge', merge, 422)
        merge['choices'][path] = 'theirs'
        self.post(left, 'merge', {**merge, 'source_id': self.v1}, 409)
        combined = self.post(left, 'merge', merge)
        self.assertEqual(combined['version'], 4)
        self.assertEqual(combined['params']['risk']['stop_loss_pct'], .05)
        self.assertEqual(combined['params']['risk']['max_holding_days'], 10)
        self.assertEqual(combined['params']['signal']['lookback_window'], 10)
        v4 = combined['id']
        admit = {'expected_main_id': left, 'message': 'merge'}
        self.post(v4, 'admit', admit, 409)
        self.verify(v4)
        self.post(v4, 'admit', admit)
        history = self.history(v4)
        self.assertIsNone(history['current_id'])
        self.assertEqual(next(e for e in history['events'] if e['action'] == 'merge')['second_parent_id'], right)
        release = {'message': 'select', 'preview_token': history['preview_token']}
        self.db.add(SignalScanPlan(name='watch', version_policy='current', universe_mode='market',
            market='US', strategies=[{'strategy_key': self.parent.strategy_key}]))
        self.db.commit()
        self.post(v4, 'set-current', release, 409)
        release['preview_token'] = self.history(v4)['preview_token']
        self.post(v4, 'set-current', release)
        self.post(v4, 'refs', {'kind': 'tag', 'name': 'stable'})
        self.post(left, 'refs', {'kind': 'tag', 'name': 'stable'}, 409)
        restored = self.post(v4, 'revert', {'message': 'recover', 'source_id': left})
        history = self.history(restored['id'])
        self.assertEqual(history['current_id'], v4)
        self.assertNotIn(restored['id'], history['verified_ids'])
        self.assertEqual(restored['version'], 5)
