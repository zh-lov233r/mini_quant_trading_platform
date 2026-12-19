"""HTTP contracts for daily plans, stock grouping and read-only report filters."""
from datetime import date, datetime, timezone
from unittest import TestCase
from unittest.mock import patch
import os
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine,event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from src.api.signals import router
from src.core.db import get_db
from src.models.tables import (Base, SignalObservation, SignalReport, SignalScanPlan,
    SignalScanRun, SignalScanStrategyRun)


class DailySignalApiTests(TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", poolclass=StaticPool,
                                    connect_args={"check_same_thread": False})
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        app = FastAPI()
        app.include_router(router)
        def database():
            yield self.db
        app.dependency_overrides[get_db] = database
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.db.close()
        self.engine.dispose()

    def report(self, market="US", day=date(2026, 10, 15), plan_id=None):
        scan = SignalScanRun(request_key=str(uuid4()), name="Daily", market=market,
            session_date=day, plan_id=plan_id, status="completed",
            manifest={"members": [{"instrument_id": 1, "symbol": "ABC", "name": "Frozen name"}]})
        self.db.add(scan); self.db.flush()
        report = SignalReport(scan_id=scan.id, request_key=str(uuid4()), language="en-US",
            status="completed", summary={"market": market})
        self.db.add(report); self.db.flush()
        return scan, report

    def test_report_filters_combine_before_count_and_pagination(self):
        plan_id = uuid4()
        _, target = self.report(plan_id=plan_id)
        self.report(day=date(2026, 10, 14), plan_id=plan_id)
        self.report(market="CN", plan_id=uuid4())
        self.report()
        self.db.commit()
        result = self.client.get("/api/signal-reports", params={"market": "US",
            "session_date": "2026-10-15", "plan_id": str(plan_id), "limit": 1})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual((result.json()["total"], result.json()["items"][0]["id"]), (1, str(target.id)))
        self.assertFalse(self.db.new); self.assertFalse(self.db.dirty)

    def test_stocks_and_direction_detail_share_buy_semantics_and_expiry(self):
        scan, report = self.report()
        child = SignalScanStrategyRun(scan_id=scan.id, strategy_id=uuid4(), strategy_type="trend",
            version=2, params_hash="hash", algorithm_revision="fixture", runtime={"name": "Trend"})
        self.db.add(child); self.db.flush()
        for direction, passing in [("bullish", True), ("bearish", True), ("bullish", False)]:
            self.db.add(SignalObservation(scan_id=scan.id, strategy_run_id=child.id, instrument_id=1,
                symbol_as_of="ABC", session_date=scan.session_date, event_type="entry",
                event_kind="condition", direction=direction, event_key=str(uuid4()),
                passes_signal_filters=passing, evidence={}, snapshot_ref="snapshot"))
        self.db.commit()
        statements = []
        def record_sql(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)
        event.listen(self.engine, "before_cursor_execute", record_sql)
        result = self.client.get(f"/api/signal-reports/{report.id}/stocks")
        event.remove(self.engine, "before_cursor_execute", record_sql)
        self.assertTrue(all("signal_reports.document" not in statement for statement in statements))
        self.assertEqual(result.status_code, 200, result.text)
        stock = result.json()["items"][0]
        self.assertEqual((result.json()["total"], stock["signal_count"], stock["name"]), (1, 1, "Frozen name"))
        self.assertEqual(stock["strategies"][0]["version"], 2)
        details = self.client.get(f"/api/signal-reports/{report.id}/observations",
            params={"instrument_id": 1, "direction": "bullish", "passes": "true"})
        self.assertEqual(details.status_code, 200, details.text)
        self.assertEqual(details.json()["total"], 1)
        self.assertEqual(self.client.get(f"/api/signal-reports/{report.id}/observations",
            params={"passes": "all"}).json()["total"], 3)
        report.expired_at = datetime.now(timezone.utc); self.db.commit()
        self.assertEqual(self.client.get(f"/api/signal-reports/{report.id}/stocks").status_code, 410)

    def test_latest_available_excludes_unpublished_expired_and_does_not_load_bodies(self):
        _, published = self.report(day=date(2026, 10, 13))
        published.published_at = datetime.now(timezone.utc)
        _, expired = self.report(day=date(2026, 10, 14))
        expired.published_at = expired.expired_at = datetime.now(timezone.utc)
        _, queued = self.report(day=date(2026, 10, 15)); queued.status = "queued"
        self.db.commit()
        statements = []
        def record_sql(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)
        event.listen(self.engine, "before_cursor_execute", record_sql)
        response = self.client.get("/api/signal-reports", params={"market": "US", "available": True, "limit": 1})
        event.remove(self.engine, "before_cursor_execute", record_sql)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((response.json()["total"], response.json()["items"][0]["id"]), (1, str(published.id)))
        self.assertTrue(all("signal_reports.document" not in statement for statement in statements))

    def test_invalid_selection_is_rejected_and_broken_current_plan_stays_visible(self):
        from src.schemas.signals import PlanCreate
        defaults = PlanCreate(market="US", strategy_keys=["trend"])
        self.assertEqual((defaults.universe_mode, defaults.version_policy, defaults.retention_sessions), ("market", "current", 20))
        base = {"name": "Daily", "market": "US", "universe_mode": "market", "version_policy": "current"}
        for extra in ({"strategy_keys": []}, {"strategy_keys": ["trend"], "strategy_ids": [str(uuid4())]},
                      {"strategy_keys": ["trend", "trend"]}, {"strategy_keys": ["trend"], "basket_id": str(uuid4())}):
            with self.subTest(extra=extra):
                self.assertEqual(self.client.post("/api/signal-scan-plans", json={**base, **extra}).status_code, 422)
        plan = SignalScanPlan(name="Missing family", market="CN", universe_mode="market",
            version_policy="current", basket_id=None, strategies=[{"strategy_key": "missing"}],
            language="zh-CN", recipients=[], retention_sessions=20, enabled=True)
        self.db.add(plan); self.db.commit()
        with patch.dict(os.environ, {"SIGNAL_SCAN_SCHEDULER_ENABLED": "true",
                "SIGNAL_REPORT_DELIVERY_ENABLED": "true", "SIGNAL_SMTP_HOST": "fixture",
                "SIGNAL_SMTP_FROM": "fixture@example.com"}):
            plan.recipients = ["fixture@example.com"]; self.db.commit()
            response = self.client.get("/api/signal-scan-plans")
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()["items"][0]
        self.assertEqual((item["runtime_status"], item["strategy_keys"]), ("blocked", ["missing"]))
        self.assertIn("current_strategy_missing", item["runtime_reason"])
