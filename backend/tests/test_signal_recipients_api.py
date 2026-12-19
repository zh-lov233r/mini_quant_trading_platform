"""Saved recipient suggestions combine task configuration and delivery history."""
from datetime import date
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine,event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from src.api.signals import router
from src.core.db import get_db
from src.models.tables import Base,SignalScanPlan,SignalScanRun,SignalReport,SignalReportDelivery


class SignalRecipientApiTests(TestCase):
    def setUp(self):
        self.engine=create_engine("sqlite://",poolclass=StaticPool,connect_args={"check_same_thread":False})
        Base.metadata.create_all(self.engine)
        self.db=Session(self.engine,expire_on_commit=False)
        app=FastAPI();app.include_router(router)
        def database():yield self.db
        app.dependency_overrides[get_db]=database
        self.client=TestClient(app)

    def tearDown(self):
        self.client.close();self.db.close();self.engine.dispose()

    def plan(self,recipients):
        row=SignalScanPlan(name="Disabled task",market="US",universe_mode="market",version_policy="current",
                           strategies=[],recipients=recipients,enabled=False)
        self.db.add(row)

    def deliveries(self,recipients):
        scan=SignalScanRun(request_key=str(uuid4()),name="Fixture",market="US",session_date=date(2026,10,15),manifest={})
        self.db.add(scan);self.db.flush()
        report=SignalReport(scan_id=scan.id,request_key=str(uuid4()),language="en-US")
        self.db.add(report);self.db.flush()
        for recipient in recipients:self.db.add(SignalReportDelivery(report_id=report.id,recipient=recipient,status="sent"))

    def test_combines_exact_addresses_deduplicates_and_only_reads(self):
        self.plan(["Alpha@example.com","shared@example.com"])
        self.plan(["shared@example.com"])
        self.deliveries(["shared@example.com","zeta@example.com"])
        self.db.commit()
        statements=[]
        def observe(conn,cursor,statement,parameters,context,executemany):statements.append(statement)
        event.listen(self.engine,"before_cursor_execute",observe)
        with patch("src.services.signal_report_delivery.validate_smtp",side_effect=AssertionError("suggestions must not require SMTP")), \
             patch("smtplib.SMTP",side_effect=AssertionError("suggestions must not send mail")):
            response=self.client.get("/api/signal-recipients")
        event.remove(self.engine,"before_cursor_execute",observe)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json(),{"items":["Alpha@example.com","shared@example.com","zeta@example.com"]})
        self.assertFalse(self.db.new);self.assertFalse(self.db.dirty)
        self.assertFalse(any(sql.lstrip().upper().startswith(("INSERT","UPDATE","DELETE")) for sql in statements))

    def test_search_precedes_limit_and_escapes_wildcards(self):
        self.plan([f"task{i:02}@example.com" for i in range(20)])
        self.deliveries([f"zdelivery{i:02}@example.com" for i in range(21)]+["percent%tag@example.com"])
        self.db.commit()
        self.assertEqual(len(self.client.get("/api/signal-recipients").json()["items"]),20)
        response=self.client.get("/api/signal-recipients",params={"q":" DELIVERY19 ","limit":1})
        self.assertEqual(response.json(),{"items":["zdelivery19@example.com"]})
        self.assertEqual(self.client.get("/api/signal-recipients",params={"q":"%"}).json(),{"items":["percent%tag@example.com"]})
        self.assertEqual(self.client.get("/api/signal-recipients",params={"q":"new-address"}).json(),{"items":[]})
        for params in ({"limit":0},{"limit":101},{"q":"x"*101}):
            with self.subTest(params=params):self.assertEqual(self.client.get("/api/signal-recipients",params=params).status_code,422)
