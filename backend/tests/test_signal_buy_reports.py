from copy import deepcopy
from datetime import date, datetime, time, timedelta, timezone
from email import policy
from email.parser import BytesParser
import json
import os
import smtplib
import time as clock
import tracemalloc
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from src.models.tables import Base, SignalMarketSession, SignalObservation, SignalReportDelivery, SignalScanRun, SignalScanStrategyRun
from src.services.signal_report_delivery import send_delivery
from src.services.signal_report_rendering import render, result_label
from src.services.signal_report_service import build_document, compare_previous, enqueue_report, expiry, publish_report
from src.services.signal_stock_results import stock_results


class BuySignalReportTests(TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def scan(self, size=3):
        scan = SignalScanRun(id=uuid4(), request_key=str(uuid4()), name="Daily scan", market="US",
                             session_date=date(2026, 10, 15), status="completed",
                             manifest={"members": [{"instrument_id": i, "symbol": f"S{i:05}", "name": f"Frozen company {i}"}
                                                   for i in range(1, size + 1)]}, coverage={}, assets={})
        self.db.add(scan)
        self.db.flush()
        return scan

    def child(self, scan, name="Trend", version=1, strategy_id=None):
        child = SignalScanStrategyRun(id=uuid4(), scan_id=scan.id, strategy_id=strategy_id or uuid4(),
                                      strategy_type="trend", version=version, params_hash="hash", algorithm_revision="revision",
                                      runtime={"name": name}, status="completed",
                                      coverage={"expected": len(scan.manifest["members"]), "evaluated": len(scan.manifest["members"]),
                                                "not_evaluated": 0, "reasons": {}})
        self.db.add(child)
        self.db.flush()
        return child

    def observation(self, scan, child, instrument=1, direction="bullish", passing=True, event="entry", symbol=None):
        identity = uuid5(NAMESPACE_URL, f"{child.id}:{instrument}:{event}")
        return dict(id=identity, scan_id=scan.id, strategy_run_id=child.id, instrument_id=instrument,
                    symbol_as_of=symbol or f"S{instrument:05}", session_date=scan.session_date,
                    event_type=event, event_kind="condition", direction=direction, event_key=str(identity),
                    passes_signal_filters=passing, evidence={"reason": "Fixture"}, snapshot_ref="frozen")

    def insert(self, observations):
        self.db.execute(insert(SignalObservation), observations)
        self.db.flush()

    def test_buy_filter_summary_and_stock_grouping_preserve_audit_counts(self):
        scan = self.scan()
        first, second = self.child(scan), self.child(scan, "Other", 4)
        rows = [self.observation(scan, first), self.observation(scan, first, event="confirmation"),
                self.observation(scan, second), self.observation(scan, second, 2, direction="bearish"),
                self.observation(scan, second, 3, passing=False)]
        self.insert(rows)
        report = enqueue_report(self.db, scan, "en-US", "summary")
        doc = build_document(self.db, report)
        self.assertEqual({key: doc["summary"][key] for key in ("observation_count", "instrument_count", "audit_observation_count", "buy_signal_count", "buy_stock_count")},
                         {"observation_count": 4, "instrument_count": 2, "audit_observation_count": 5, "buy_signal_count": 3, "buy_stock_count": 1})
        result = stock_results(self.db, scan)
        self.assertEqual(result["total"], 1)
        stock = result["items"][0]
        self.assertEqual((stock["symbol"], stock["name"], stock["signal_count"]), ("S00001", "Frozen company 1", 3))
        hits = {hit["strategy_run_id"]: hit for hit in stock["strategies"]}
        self.assertEqual(hits[str(first.id)]["signal_count"], 2)
        self.assertEqual(hits[str(first.id)]["signal_id"], min(str(row["id"]) for row in rows[:2]))
        self.assertEqual(hits[str(second.id)]["version"], 4)

    def test_filters_count_before_pagination_and_match_frozen_names(self):
        scan = self.scan(57)
        first, second = self.child(scan), self.child(scan, "Other")
        self.insert([self.observation(scan, first, i) for i in range(1, 58)] +
                    [self.observation(scan, second, i) for i in range(1, 58, 2)])
        page = stock_results(self.db, scan)
        self.assertEqual((len(page["items"]), page["total"]), (50, 57))
        self.assertEqual([item["instrument_id"] for item in stock_results(self.db, scan, offset=50)["items"]], list(range(51, 58)))
        filtered = stock_results(self.db, scan, q="FROZEN company 5", strategy_run_id=second.id, limit=2, offset=1)
        self.assertEqual(filtered["total"], 5)
        self.assertEqual([item["instrument_id"] for item in filtered["items"]], [51, 53])
        self.assertTrue(all(len(item["strategies"]) == 1 for item in filtered["items"]))
        self.assertEqual(stock_results(self.db, scan, q="S00057")["total"], 1)
        self.assertEqual(stock_results(self.db, scan, q="%")["total"], 0)
        self.assertEqual(stock_results(self.db, scan, strategy_run_id=uuid4())["total"], 0)

    def test_buy_comparison_ignores_bearish_changes_and_rejects_version_change(self):
        previous = self.scan()
        child = self.child(previous)
        self.insert([self.observation(previous, child), self.observation(previous, child, 2, direction="bearish")])
        report = enqueue_report(self.db, previous, "en-US", "previous")
        publish_report(self.db, report)
        current = self.scan()
        current.session_date += timedelta(days=1)
        next_child = self.child(current, strategy_id=child.strategy_id)
        current_observations = [{"instrument_id": 1, "strategy_id": str(child.strategy_id), "event_type": "entry", "passes_signal_filters": True, "direction": "bullish"}]
        comparison = compare_previous(self.db, current, current_observations)
        self.assertEqual((comparison["status"], comparison["continuing"], comparison["added"], comparison["removed"]), ("compared", 1, [], []))
        next_child.version = 2
        self.db.flush()
        self.assertEqual(compare_previous(self.db, current, current_observations)["status"], "not_comparable")

    def test_zero_vs_failure_labels_and_bilingual_mail_include_coverage_and_version(self):
        scan = self.scan()
        child = self.child(scan, "Frozen strategy", 7)
        for language, zero, incomplete, failed in [("en-US", "No buy signals", "Incomplete coverage", "Scan failed"),
                                                   ("zh-CN", "当日无买入信号", "覆盖不完整", "计算失败")]:
            with self.subTest(language=language):
                report = enqueue_report(self.db, scan, language, language)
                doc = deepcopy(build_document(self.db, report))
                self.assertIn(zero, result_label(doc))
                self.assertIn("v7", render(doc, "html", summary_only=True).decode())
                doc["strategy_sections"][0]["coverage"]["not_evaluated"] = 1
                self.assertIn(incomplete, result_label(doc))
                self.assertNotIn(zero, result_label(doc))
                doc["summary"]["status"] = "failed"
                self.assertIn(failed, result_label(doc))
        child.coverage = {"expected": 3, "evaluated": 2, "not_evaluated": 1, "reasons": {"missing_session": 1}}
        child.status = "partial"
        scan.status = "partial"
        report = enqueue_report(self.db, scan, "en-US", "delivery")
        publish_report(self.db, report)
        delivery = SignalReportDelivery(report_id=report.id, recipient="fixture@example.com", attempts=1)
        self.db.add(delivery)
        self.db.flush()
        client = MagicMock()
        client.mail.return_value = client.rcpt.return_value = (250, b"ok")
        client.data.side_effect = smtplib.SMTPDataError(550, b"rejected")
        with patch.dict(os.environ, {"SIGNAL_REPORT_DELIVERY_ENABLED": "true", "SIGNAL_SMTP_HOST": "fixture", "SIGNAL_SMTP_FROM": "fixture@example.com"}), patch("smtplib.SMTP", return_value=client):
            send_delivery(self.db, delivery, report)
        message = BytesParser(policy=policy.default).parsebytes(client.data.call_args.args[0])
        self.assertIn("Incomplete coverage", message["Subject"])
        self.assertIn("US", message["Subject"])
        plain = message.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("Buy signals / distinct stocks: 0 / 0", plain)
        self.assertIn("Frozen strategy · v7", plain)
        self.assertIn("Coverage: 2/3", plain)
        self.assertIn(report.document["report_url"], plain)
        self.assertEqual((delivery.status, report.status), ("failed", "completed"))

    def test_twenty_complete_sessions_start_after_publication(self):
        published = datetime(2026, 10, 1, 21, tzinfo=timezone.utc)
        openings = []
        for offset in range(36):
            day = published.date() + timedelta(days=offset)
            opened = day.weekday() < 5 and day != date(2026, 10, 12)
            opens = datetime.combine(day, time(13, 30), timezone.utc) if opened else None
            closes = datetime.combine(day, time(20), timezone.utc) if opened else None
            self.db.add(SignalMarketSession(market="US", session_date=day, is_open=opened, opens_at=opens, closes_at=closes, source="fixture"))
            if opens and opens > published:
                openings.append(closes)
        self.db.flush()
        self.assertEqual(expiry(self.db, "US", published, 20), (openings[19], None))

    def test_market_sized_page_is_bounded(self):
        scan = self.scan(8000)
        first, second = self.child(scan), self.child(scan, "Other")
        self.insert([self.observation(scan, first, i) for i in range(1, 8001)] +
                    [self.observation(scan, second, i) for i in range(1, 8001)])
        self.db.commit()
        _ = scan.manifest
        tracemalloc.start()
        started = clock.perf_counter()
        result = stock_results(self.db, scan, offset=7950)
        elapsed = clock.perf_counter() - started
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        size = len(json.dumps(result).encode())
        self.assertEqual((len(result["items"]), result["total"]), (50, 8000))
        self.assertLess(size, 65536)
        self.assertLess(peak, 8 * 1024 * 1024)
        print(f"signal stocks scale: 8000 stocks / 16000 observations; {elapsed:.3f}s; {peak} peak Python bytes; {size} response bytes")
