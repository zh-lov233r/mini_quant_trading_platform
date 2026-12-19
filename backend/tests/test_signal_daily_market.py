"""Daily market membership and frozen-version boundaries; no vendor or SMTP IO."""
from datetime import date, datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
import os

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from src.models.tables import (Base, Instrument, Strategy, MarketDataMaintenanceState,
    SignalDataReady, SignalMarketSession, SignalScanRun, SignalScanStrategyRun, SignalObservation, SignalReport)
from src.schemas.signals import PlanCreate, ScanCreate
from src.services import signal_scan_service as scans
from src.services.signal_scan_job_service import schedule_ready, run_once
from src.services.signal_schema_service import missing_signal_tables
from src.services.strategy_registry import normalize_strategy_params

UTC = timezone.utc
DAY = date(2026, 9, 1)


class DailyMarketTests(TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.db.add(MarketDataMaintenanceState(id=1, status="ready"))
        self.instrument(1, "AAA")
        self.strategy = self.make_strategy()
        self.ready()
        self.directory = TemporaryDirectory()
        self.env = patch.dict(os.environ, {"SIGNAL_SCAN_SCHEDULER_ENABLED": "true",
            "SIGNAL_REPORT_DELIVERY_ENABLED": "true", "SIGNAL_SMTP_HOST": "mock",
            "SIGNAL_SMTP_FROM": "mock@example.com", "SIGNAL_REPORT_STORAGE_DIR": self.directory.name})
        self.env.start()
        self.db.commit()

    def tearDown(self):
        self.db.close(); self.engine.dispose(); self.env.stop(); self.directory.cleanup()

    def instrument(self, identity, symbol, **changes):
        values = dict(id=identity, share_class_figi=str(uuid4()), ticker_canonical=symbol,
            exchange="XNAS", asset_type="CS", currency="USD", locale="us", market="stocks", is_active=True)
        row = Instrument(**{**values, **changes})
        self.db.add(row); self.db.flush()
        return row

    def make_strategy(self, **changes):
        kind = changes.get("strategy_type", "trend")
        values = dict(strategy_key="trend-family", version=1, is_current=True, name="Trend",
            strategy_type=kind, algorithm_revision=scans.CATALOG[kind]["algorithm_revision"],
            params=normalize_strategy_params(kind, {}))
        row = Strategy(**{**values, **changes})
        self.db.add(row); self.db.flush()
        return row

    def ready(self, market="US", day=DAY, version="v1"):
        self.db.merge(SignalDataReady(market=market, session_date=day, version=version,
            coverage={"scope": "market"}, valid=True))
        self.db.merge(SignalMarketSession(market=market, session_date=day, is_open=True,
            opens_at=datetime.combine(day, datetime.min.time(), UTC) + timedelta(hours=13, minutes=30),
            closes_at=datetime.combine(day, datetime.min.time(), UTC) + timedelta(hours=20), source="fixture"))
        self.db.flush()

    def payload(self, **changes):
        values = dict(name="Daily", market="US", universe_mode="market", version_policy="current",
            strategy_keys=[self.strategy.strategy_key], recipients=["fixture@example.com"], enabled=True)
        return PlanCreate(**{**values, **changes})

    def test_membership_includes_missing_quotes_and_respects_listing_windows_and_market(self):
        self.instrument(2, "IPO", listed_at=DAY)
        self.instrument(3, "LAST", delisted_at=DAY, is_active=False)
        self.instrument(4, "FUTURE", listed_at=DAY + timedelta(days=1))
        self.instrument(5, "OLD", delisted_at=DAY - timedelta(days=1), is_active=False)
        self.instrument(6, "UNKNOWN", is_active=False)
        self.instrument(7, "ETF", asset_type="ETF")
        self.instrument(8, "INDEX", asset_type="INDEX")
        self.instrument(9, "600000.SH", currency="CNY", locale="cn")
        self.instrument(10, "FOREIGN", locale="ca")
        selected = scans.members(self.db, None, "US", universe_mode="market", session=DAY)
        self.assertEqual([row["instrument_id"] for row in selected], [1, 2, 3])
        self.assertEqual(scans.members(self.db, None, "CN", universe_mode="market", session=DAY)[0]["instrument_id"], 9)

    def test_current_version_changes_only_at_enqueue_and_retry_keeps_exact_snapshot(self):
        plan = scans.create_plan(self.db, self.payload())
        self.assertEqual(plan.strategies, [{"strategy_key": self.strategy.strategy_key}])
        self.assertEqual(plan.retention_sessions, 20)
        pending = self.make_strategy(version=2, is_current=False, name="Next version")
        first = scans.enqueue_scan(self.db, self.payload(session_date=DAY), "first", plan=plan)
        self.assertEqual(first.manifest["strategies"][0]["version"], 1)
        self.strategy.is_current = False; self.db.flush()
        pending.is_current = True; self.db.flush()
        self.assertIs(scans.enqueue_scan(self.db, self.payload(session_date=DAY), "first", plan=plan), first)
        self.assertEqual(first.manifest["strategies"][0]["strategy_id"], str(self.strategy.id))
        tomorrow = DAY + timedelta(days=1); self.ready(day=tomorrow, version="v2")
        second = scans.enqueue_scan(self.db, self.payload(session_date=tomorrow), "second", plan=plan)
        self.assertEqual(second.manifest["strategies"][0]["strategy_id"], str(pending.id))
        self.assertEqual(second.manifest["data_version"], "v2")

    def test_missing_archived_or_unavailable_current_never_falls_back(self):
        plan = scans.create_plan(self.db, self.payload())
        for change, expected in [(dict(status="archived"), "strategy_archived"),
                (dict(status="active", algorithm_revision=-1), "algorithm_revision_unavailable"),
                (dict(algorithm_revision=self.strategy.algorithm_revision, is_current=False), "current_strategy_missing")]:
            for key, value in change.items(): setattr(self.strategy, key, value)
            self.db.flush()
            with self.subTest(expected=expected), self.assertRaisesRegex(ValueError, expected):
                scans.resolve_plan_strategies(self.db, plan)
            self.assertEqual(scans.plan_status(self.db, plan)["runtime_status"], "blocked")
        self.assertEqual(list(self.db.scalars(select(SignalScanRun))), [])

    def test_cross_market_benchmark_is_rejected_without_rewriting_params(self):
        self.instrument(2, "SPY", asset_type="ETF")
        self.instrument(3, "600000.SH", currency="CNY", locale="cn")
        sr = self.make_strategy(strategy_key="sr", strategy_type="support_resistance",
            params=normalize_strategy_params("support_resistance", {"risk": {"market_filter_enabled": True, "market_filter_symbol": "SPY"}}))
        before = sr.params.copy()
        with self.assertRaisesRegex(ValueError, "cross_market_filter_unsupported"):
            scans.create_plan(self.db, self.payload(market="CN", strategy_keys=["sr"]))
        self.assertEqual(sr.params, before)

    def test_automatic_enqueue_requires_closed_calendar_and_freezes_early_close(self):
        plan = scans.create_plan(self.db, self.payload())
        session = self.db.get(SignalMarketSession, ("US", DAY))
        session.closes_at = datetime.now(UTC) + timedelta(hours=1); self.db.flush()
        with self.assertRaisesRegex(ValueError, "market_session_not_closed"):
            scans.enqueue_scan(self.db, self.payload(session_date=DAY), "early", plan=plan)
        session.closes_at = datetime(2026, 9, 1, 17, tzinfo=UTC); self.db.flush()
        scan = scans.enqueue_scan(self.db, self.payload(session_date=DAY), "early", plan=plan)
        scans.validate_scan_inputs(self.db, scan)
        session.is_open = False; self.db.flush()
        with self.assertRaisesRegex(scans.ScanInputUnavailable, "market_calendar_unavailable"):
            scans.validate_scan_inputs(self.db, scan)

    def test_changed_or_invalid_ready_generation_is_not_automatically_retried(self):
        plan = scans.create_plan(self.db, self.payload())
        scan = scans.enqueue_scan(self.db, self.payload(session_date=DAY), "stale", plan=plan)
        ready = self.db.get(SignalDataReady, ("US", DAY)); ready.version = "revised"
        self.db.commit()
        with patch("src.services.signal_scan_job_service.schedule_ready", return_value=0), \
             patch("src.services.signal_scan_job_service.reconcile"), \
             patch.object(scans, "load_history", side_effect=AssertionError("must reject before any market read")):
            self.assertTrue(run_once(sessionmaker(self.engine, expire_on_commit=False)))
        self.db.refresh(scan)
        self.assertEqual((scan.status, scan.attempts), ("failed", 1))
        self.assertIn("market_data_changed", scan.error)
        ready.version = "v1"; ready.valid = False; self.db.flush()
        with self.assertRaises(scans.ScanInputUnavailable): scans.validate_scan_inputs(self.db, scan)

    def test_scheduler_uses_latest_ready_independently_per_market_and_is_idempotent(self):
        plan = scans.create_plan(self.db, self.payload())
        self.instrument(2, "600000.SH", currency="CNY", locale="cn")
        cn = scans.create_plan(self.db, self.payload(market="CN"))
        self.ready(day=DAY + timedelta(days=1), version="latest")
        self.ready(market="CN", day=DAY - timedelta(days=1))
        self.assertEqual(schedule_ready(self.db), 2)
        self.assertEqual(schedule_ready(self.db), 0)
        runs = {row.plan_id: row for row in self.db.scalars(select(SignalScanRun))}
        self.assertEqual(runs[plan.id].session_date, DAY + timedelta(days=1))
        self.assertEqual(runs[cn.id].session_date, DAY - timedelta(days=1))
        self.ready(day=DAY + timedelta(days=1), version="revised")
        self.assertEqual(schedule_ready(self.db), 0)

    def test_missing_bars_remain_in_expected_coverage_and_make_partial_result(self):
        from backend.tests.test_native_nine_strategy_golden import NativeNineStrategyGoldenTests
        helper = NativeNineStrategyGoldenTests(); helper.setUp()
        self.strategy.params = helper._runtime("trend")["params"]
        self.instrument(2, "MISSING")
        scan = scans.enqueue_scan(self.db, ScanCreate(market="US", universe_mode="market",
            strategy_ids=[self.strategy.id], session_date=DAY), "coverage")
        row = {**helper._stateless_days("trend")[0][1]["S01"], "symbol": "AAA", "dt_ny": DAY}
        with patch.object(scans, "load_history", return_value={1: [row], 2: []}):
            scans.execute_scan(self.db, scan, self.db)
        self.db.flush()
        self.assertEqual(scan.status, "partial")
        child = self.db.scalar(select(SignalScanStrategyRun))
        self.assertEqual(child.coverage, dict(expected=2, evaluated=1, not_evaluated=1, reasons={"missing_session": 1}))
        observation = self.db.scalar(select(SignalObservation))
        self.assertEqual((observation.instrument_id, observation.direction, observation.passes_signal_filters), (1, "bullish", True))

    def test_plan_runtime_projection_is_read_only_and_tracks_configuration_and_publication(self):
        plan = scans.create_plan(self.db, self.payload())
        self.assertEqual(scans.plan_status(self.db, plan)["runtime_status"], "waiting_data")
        scan = scans.enqueue_scan(self.db, self.payload(session_date=DAY), "projection", plan=plan)
        self.assertEqual(scans.plan_status(self.db, plan)["runtime_status"], "queued")
        scan.status = "completed"
        report = SignalReport(scan_id=scan.id, request_key="report", language="en-US", automatic=True,
            status="completed", published_at=datetime.now(UTC))
        self.db.add(report); self.db.commit()
        with patch.object(self.db, "execute", wraps=self.db.execute) as reads:
            value = scans.plan_status(self.db, plan)
        sql = "\n".join(str(call.args[0]) for call in reads.call_args_list)
        for column in ("signal_scan_runs.manifest", "signal_scan_runs.assets", "signal_scan_runs.coverage", "signal_reports.document", "signal_reports.assets"):
            self.assertNotIn(column, sql)
        self.assertEqual(value["runtime_status"], "published")
        self.assertFalse(self.db.new); self.assertFalse(self.db.dirty)
        self.ready(day=DAY + timedelta(days=1))
        self.assertEqual(scans.plan_status(self.db, plan)["runtime_status"], "waiting_data")
        plan.enabled = False; self.db.flush()
        self.assertEqual(scans.plan_status(self.db, plan)["runtime_status"], "disabled")

    def test_schema_check_detects_missing_plan_columns_without_changing_records(self):
        with self.engine.begin() as conn:
            conn.execute(text("DROP TABLE signal_scan_plans"))
            conn.execute(text("CREATE TABLE signal_scan_plans (basket_id TEXT NOT NULL)"))
        missing = missing_signal_tables(self.db)
        self.assertEqual(missing, ["signal_scan_plans.basket_id_nullable", "signal_scan_plans.universe_mode", "signal_scan_plans.version_policy"])

    def test_status_read_does_not_create_missing_maintenance_state(self):
        plan = scans.create_plan(self.db, self.payload())
        self.db.delete(self.db.get(MarketDataMaintenanceState, 1)); self.db.commit()
        self.assertEqual(scans.plan_status(self.db, plan)["runtime_status"], "waiting_data")
        self.assertIsNone(self.db.get(MarketDataMaintenanceState, 1))
        self.assertFalse(self.db.new); self.assertFalse(self.db.dirty)
