from datetime import date
from io import BytesIO
from http.client import IncompleteRead
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from unittest import TestCase
from unittest.mock import MagicMock, patch
import subprocess

from backend.utils import backfill_adjusted_prices as adjustments
from backend.utils import run_daily_market_backfill as runner
from backend.utils import massive_enrichment_common as network
from backend.utils.signal_market_state import coverage_is_ready, publish_ready


class MarketBackfillRecoveryTests(TestCase):
    def test_first_ex_action_quote_anchors_both_price_series_without_a_previous_close(self):
        bars = [adjustments.BarRow(date(2024, 1, 2), 10, 10, 10, 10),
                adjustments.BarRow(date(2024, 1, 3), 5, 5, 5, 5)]
        actions = [adjustments.ActionRow(date(2024, 1, 2), 'cash_dividend', None, None, 103.75),
                   adjustments.ActionRow(date(2024, 1, 2), 'reverse_split', 10, 1, None),
                   adjustments.ActionRow(date(2024, 1, 3), 'split', 1, 2, None)]
        rows = adjustments._compute_adjusted_rows(1, bars, actions)
        self.assertEqual([row[7] for row in rows], [5, 5])
        self.assertEqual([row[11] for row in rows], [10, 10])
        self.assertEqual(rows[0][3], 1)
        without_first_event = adjustments._compute_adjusted_rows(1, bars, actions[-1:])
        self.assertEqual(rows, without_first_event)

    def test_share_actions_without_an_ex_date_bar_adjust_across_the_quote_gap(self):
        days = [date(2025, 1, d) for d in (6, 7, 9, 10)]
        for kind, old, new in (('split', 1, 2), ('reverse_split', 2, 1), ('stock_dividend', 2, 3)):
            with self.subTest(kind=kind):
                post = 120 * old / new
                bars = [adjustments.BarRow(d, p, p, p, p) for d, p in zip(days, (120, 120, post, post))]
                action = adjustments.ActionRow(date(2025, 1, 8), kind, old, new, None)
                full = adjustments._compute_adjusted_rows(1, bars, [action])
                self.assertEqual([r[1] for r in full], days)
                self.assertEqual([r[7] for r in full], [post] * 4)
                self.assertEqual([r[11] for r in full], [120] * 4)
                forward = adjustments._compute_adjusted_rows(1, bars, [action], validation_scope='forward_only')
                self.assertEqual(forward, [(*r[:3], *r[4:8]) for r in full])

    def test_gap_share_factors_compound_once_and_ignore_events_outside_the_bars(self):
        bars = [adjustments.BarRow(date(2025, 1, d), p, p, p, p) for d, p in ((6, 120), (10, 40))]
        actions = [adjustments.ActionRow(date(2025, 1, d), 'split', 1, ratio, None)
                   for d, ratio in ((3, 10), (8, 2), (10, 1.5), (13, 5))]
        rows = adjustments._compute_adjusted_rows(1, bars, actions)
        self.assertEqual([r[7] for r in rows], [40, 40])
        self.assertEqual([r[11] for r in rows], [120, 120])

    def test_cash_distribution_in_an_unresolved_action_gap_needs_review(self):
        bars = [adjustments.BarRow(date(2025, 1, d), p, p, p, p) for d, p in ((6, 100), (9, 49))]
        split = adjustments.ActionRow(date(2025, 1, 8), 'split', 1, 2, None)
        cash = adjustments.ActionRow(date(2025, 1, 9), 'cash_dividend', None, None, 2)
        absent = adjustments.ActionRow(date(2025, 1, 7), 'cash_dividend', None, None, 1)
        for actions in ([absent], [split, cash], [absent, split]):
            with self.subTest(actions=actions), self.assertRaisesRegex(ValueError, 'cash.*quote gap'):
                adjustments._compute_adjusted_rows(1, bars, actions)
        same_day = adjustments.ActionRow(cash.ex_date, 'split', 1, 2, None)
        rows = adjustments._compute_adjusted_rows(1, bars, [same_day, cash])
        self.assertEqual([r[7] for r in rows], [49, 49])

    def test_invalid_interior_dividend_does_not_inherit_the_first_quote_exception(self):
        for previous, amount in ((None, 1), (10, 10), (10, 11)):
            bars = [adjustments.BarRow(date(2024, 1, 2), previous, previous, previous, previous),
                    adjustments.BarRow(date(2024, 1, 3), 5, 5, 5, 5)]
            with self.subTest(previous=previous, amount=amount), self.assertRaises(ValueError):
                adjustments._compute_adjusted_rows(1, bars,
                    [adjustments.ActionRow(date(2024, 1, 3), 'cash_dividend', None, None, amount)])

    def test_forward_adjustment_calculates_only_forward_fields(self):
        bars = [adjustments.BarRow(date(2024, 1, 2), 100, 100, 100, 100),
                adjustments.BarRow(date(2024, 1, 3), 50, 50, 50, 50)]
        rows = adjustments._compute_adjusted_rows(1, bars,
            [adjustments.ActionRow(date(2024, 1, 3), 'split', 1, 2, None)], validation_scope='forward_only')
        self.assertEqual(rows, [(1, date(2024, 1, 2), .5, 50, 50, 50, 50),
            (1, date(2024, 1, 3), 1, 50, 50, 50, 50)])
        conn = MagicMock()
        adjustments._flush_stage(conn, rows, validation_scope='forward_only')
        cursor = conn.cursor.return_value.__enter__.return_value
        self.assertIn(adjustments.APPLY_FORWARD_STAGE_SQL, [call.args[0] for call in cursor.execute.call_args_list])
        self.assertNotIn('bwd_factor', adjustments.APPLY_FORWARD_STAGE_SQL)
        for field in ('open_ba', 'high_ba', 'low_ba', 'close_ba'):
            self.assertNotIn(field, adjustments.APPLY_FORWARD_STAGE_SQL)

    def test_forward_only_scope_cannot_publish_signal_readiness(self):
        from backend.utils import signal_market_state
        with patch.object(signal_market_state.psycopg, 'connect') as connect:
            with self.assertRaisesRegex(ValueError, 'requires full'):
                publish_ready('unused', 'US', date(2024, 1, 2), date(2024, 1, 3), validation_scope='forward_only')
            connect.assert_not_called()

    def test_new_split_repairs_pre_event_history(self):
        bars = [adjustments.BarRow(date(2026, 9, 3), 100, 100, 100, 100),
                adjustments.BarRow(date(2026, 9, 4), 50, 50, 50, 50)]
        old = adjustments._compute_adjusted_rows(1, bars, [])
        current = adjustments._compute_adjusted_rows(1, bars,
            [adjustments.ActionRow(date(2026, 9, 4), 'split', 1, 2, None)])
        changed = adjustments.changed_adjustment_rows(current, {r[1]: r[2:] for r in old})
        self.assertEqual(changed[0][1], date(2026, 9, 3))
        self.assertEqual(changed[0][7], 50)
        self.assertEqual(adjustments.changed_adjustment_rows(current, {r[1]: r[2:] for r in current}), [])

    def test_dividend_updates_previous_close_for_daily_return(self):
        bars = [adjustments.BarRow(date(2026, 9, 3), 63.04, 63.04, 63.04, 63.04),
                adjustments.BarRow(date(2026, 9, 4), 62.68, 62.68, 62.68, 62.68)]
        rows = adjustments._compute_adjusted_rows(1, bars,
            [adjustments.ActionRow(date(2026, 9, 4), 'cash_dividend', None, None, .32)])
        self.assertAlmostEqual(rows[0][7], 62.72)
        self.assertAlmostEqual(rows[1][7] / rows[0][7] - 1, -0.0006377551020407823)

    def test_invalid_dividend_factor_is_not_silently_replaced_with_one(self):
        for previous, amount in ((None, 1), (0, 1), (float('nan'), 1), (10, 10), (10, 11)):
            with self.subTest(previous=previous, amount=amount), self.assertRaises(ValueError):
                adjustments._event_factor_for_date(amount, previous)

    def test_catchup_keeps_recheck_window_and_older_gaps(self):
        args = SimpleNamespace(lookback_days=14,end_date='2026-09-08',start_date=None,cutoff_hour_ny=20)
        start, end, _ = runner._resolve_date_range(args, runner.CoverageWindow(date(2026,9,4),date(2026,9,4)))
        self.assertEqual((start,end),(date(2026,8,26),date(2026,9,8)))
        start, _, _ = runner._resolve_date_range(args, runner.CoverageWindow(date(2026,8,1),date(2026,8,1)))
        self.assertEqual(start,date(2026,8,2))

    def test_partial_market_and_stale_features_cannot_publish(self):
        args = dict(expected=100,present=1,bars=1,features=1,adjusted=1,valid=1,stale=0)
        self.assertFalse(coverage_is_ready(**args))
        args.update(present=100,bars=100,features=100,adjusted=100,valid=100)
        self.assertTrue(coverage_is_ready(**args))
        args['stale']=1
        self.assertFalse(coverage_is_ready(**args))
        args.update(stale=0,expected=0)
        self.assertFalse(coverage_is_ready(**args))

    def test_invalidated_history_prevents_publication(self):
        with patch('backend.utils.signal_market_state.psycopg.connect') as connect:
            connect.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = (17,)
            with self.assertRaisesRegex(ValueError, 'repair for instrument 17'):
                publish_ready('unused','US',date(2026,9,4),date(2026,9,4))

    def test_weekend_revalidates_previous_ready_session(self):
        from datetime import datetime, timezone
        from backend.utils import signal_market_state
        conn = MagicMock()
        def query(sql, params=None):
            result = MagicMock()
            if 'UNION SELECT' in sql:
                result.fetchall.return_value = [(date(2026,9,4),)]
            elif 'SELECT is_open' in sql or 'daily_feature_states' in sql:
                result.fetchone.return_value = None
            elif 'count(f.instrument_id)' in sql:
                result.fetchone.return_value = (100,100,100,100,0,datetime(2026,9,4,tzinfo=timezone.utc))
            elif 'SELECT count(*),count(b.instrument_id)' in sql:
                result.fetchone.return_value = (100,100)
            return result
        conn.execute.side_effect = query
        conn.__enter__.return_value = conn
        with patch.object(signal_market_state.psycopg,'connect',return_value=conn):
            publish_ready('unused','US',date(2026,9,5),date(2026,9,5))
        inserts = [call for call in conn.execute.call_args_list if 'INSERT INTO signal_data_ready' in call.args[0]]
        self.assertEqual(len(inserts),1)
        self.assertEqual(inserts[0].args[1][1],date(2026,9,4))

    def test_dns_and_rate_limit_retry_without_leaking_url(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value=b'{"results":[1]}'
        errors = [URLError('DNS failed'),HTTPError('https://api.massive.com/?apiKey=secret',429,'limited',{},BytesIO()),response]
        with patch.object(network.request,'urlopen',side_effect=errors) as fetch, patch.object(network.time,'sleep') as sleep:
            self.assertEqual(network.fetch_json('https://api.massive.com',api_key='secret'),{'results':[1]})
        self.assertEqual(fetch.call_count,3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list],[1,2])

    def test_auth_error_does_not_retry_or_expose_credentials(self):
        error = HTTPError('https://api.massive.com/?apiKey=secret',403,'secret',{},BytesIO(b'secret'))
        with patch.object(network.request,'urlopen',side_effect=error) as fetch, patch.object(network.time,'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError,'^Massive HTTP 403$'):
                network.fetch_json('https://api.massive.com',api_key='secret')
        self.assertEqual(fetch.call_count,1)
        sleep.assert_not_called()

    def test_incomplete_response_is_retried_from_the_start(self):
        response = MagicMock()
        response.__enter__.return_value.read.side_effect = [
            IncompleteRead(b'{"results":["partial'), b'{"results":[1]}']
        with patch.object(network.request, 'urlopen', return_value=response) as fetch, patch.object(network.time, 'sleep') as sleep:
            self.assertEqual(network.fetch_json('https://api.massive.com', api_key='secret'), {'results': [1]})
        self.assertEqual(fetch.call_count, 2)
        sleep.assert_called_once_with(1)

    def test_incomplete_response_exhausts_bounded_retries_without_body(self):
        response = MagicMock()
        response.__enter__.return_value.read.side_effect = IncompleteRead(b'private response data')
        with patch.object(network.request, 'urlopen', return_value=response) as fetch, patch.object(network.time, 'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError, r'^Massive request failed after 5 attempts \(IncompleteRead\)$'):
                network.fetch_json('https://api.massive.com', api_key='secret')
        self.assertEqual(fetch.call_count, 5)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2, 4, 8])

    def test_step_failure_keeps_reason_and_redacts_credentials(self):
        error = subprocess.CalledProcessError(1,['child'],stderr='RuntimeError: DNS failed apiKey=secret\npostgresql://user:password@host/db')
        with patch.object(runner.subprocess,'run',side_effect=error),patch('builtins.print') as output:
            with self.assertRaises(RuntimeError) as captured:
                runner._run_step('sync-security-master',runner.REPO_ROOT/'child.py',[],database_url='postgresql://user:password@host/db')
        message=str(captured.exception)
        self.assertIn('step=sync-security-master',message)
        self.assertIn('DNS failed',message)
        self.assertNotIn('secret',message)
        self.assertNotIn('password',message)
        self.assertTrue(any('status=failed elapsed_seconds=' in str(call) for call in output.call_args_list))

    def test_refresh_rejects_invalid_vendor_bar_before_staging(self):
        from datetime import datetime, timezone
        from backend.utils.backfill_missing_eod_from_massive import GroupedDailyBar, _build_stage_rows
        bar=GroupedDailyBar('TEST',datetime(2026,9,4,21,tzinfo=timezone.utc),10,9,8,10,100,None,1)
        with self.assertRaisesRegex(ValueError,'Invalid vendor OHLCV'):
            _build_stage_rows([('TEST',1)],{'TEST':bar})
