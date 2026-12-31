from datetime import date, datetime, timezone
import os
from unittest import TestCase
from unittest.mock import MagicMock, patch

from backend.utils import windows_market as job
from backend.utils import backfill_daily_features as features

URL = "postgresql://quant@127.0.0.1:5433/hzy"
D = date(2026,12,18)


class WindowsMaintenance(TestCase):
    def test_wrong_target_stops_before_connect_and_start(self):
        with patch.object(job.psycopg,"connect") as connect, patch.object(job.subprocess,"run") as run, \
                patch.object(job.Path,"is_file",return_value=True):
            with self.assertRaises(ValueError):
                job.ensure_database(URL.replace("5433","5432"))
            connect.assert_not_called()
            run.assert_not_called()

    @patch.object(job.Path,"is_file",return_value=True)
    @patch.object(job.time,"sleep")
    @patch.object(job.subprocess,"run")
    @patch.object(job.psycopg,"connect")
    def test_offline_only_starts_db_once_then_checks_cluster(self,connect,run,sleep,exists):
        db = MagicMock()
        connect.side_effect = [job.psycopg.OperationalError("refused"), db]
        db.execute.return_value.fetchone.return_value=(*job.TARGET,"public","other",False)
        with self.assertRaisesRegex(ValueError,"identity"):
            job.ensure_database(URL)
        self.assertEqual(run.call_count,1)
        self.assertEqual(run.call_args.args[0],[str(job.ROOT/"db.cmd")])

    def test_publication_requires_full_calendar_and_coverage(self):
        with patch.object(job.psycopg,"connect") as connect:
            result = connect.return_value.__enter__.return_value.execute.return_value
            for row in ((D,None,None,None,None),(D,True,datetime.now(timezone.utc),True,
                    dict(expected=100,present=98,bars=98,adjusted=98,features=98,valid=98,stale=0))):
                result.fetchall.return_value=[row]
                with self.assertRaises(ValueError):
                    job.sessions.require_sessions(URL,"US",D,D,published=True)

    def test_cutoff_localizes_daylight_saving_and_china(self):
        self.assertEqual(job.cutoff("US",datetime.fromisoformat("2026-07-01T00:00:00+00:00")),date(2026,6,30))
        self.assertEqual(job.cutoff("US",datetime.fromisoformat("2026-12-19T00:00:00+00:00")),date(2026,12,17))
        self.assertEqual(job.cutoff("CN",datetime.fromisoformat("2026-12-18T11:00:00+00:00")),D)

    @patch.object(job.time,"sleep")
    def test_retry_transient_only(self,sleep):
        probe=MagicMock(side_effect=job.requests.Timeout())
        with self.assertRaises(job.requests.Timeout):
            job.retry_probe(probe)
        self.assertEqual(probe.call_count,3)
        probe=MagicMock(side_effect=job.requests.HTTPError(response=MagicMock(status_code=401)))
        with self.assertRaises(job.requests.HTTPError):
            job.retry_probe(probe)
        self.assertEqual(probe.call_count,1)

    @patch.object(job.subprocess,"Popen")
    def test_child_safety_and_failure_propagation(self,popen):
        popen.return_value.stdout=[]
        popen.return_value.returncode=1
        with self.assertRaises(RuntimeError):
            job.child("run_daily_market_backfill",[],"US")
        env=popen.call_args.kwargs["env"]
        for suffix in ("ENABLED","SUBMIT_ORDERS"):
            self.assertEqual(env["PAPER_TRADING_SCHEDULER_"+suffix],"false")

    @patch.dict(os.environ,{"TUSHARE_TOKEN":"mock"})
    @patch.object(job.cn,"_trade_dates",return_value=[D])
    @patch.object(job,"last_dates",return_value=(None,D-job.DAY,D))
    @patch.object(job,"verify_sample",return_value=None)
    @patch.object(job,"probe")
    @patch.object(job,"child",side_effect=[None,RuntimeError("quality")])
    @patch.object(job,"audit")
    def test_cn_plan_before_apply_stop_on_failure(self,audit,child,probe,verify,last,trade):
        with patch.object(job,"verify_cn_overlap"), self.assertRaisesRegex(RuntimeError,"quality"):
            job.update(URL,"CN",D,"Catchup")
        self.assertEqual([c.args[1][0] for c in child.call_args_list],["plan","apply"])
        audit.assert_not_called()

    def test_repair_keeps_warmup_but_writes_only_from_first_change(self):
        bars=[features.Bar(71,D+i*job.DAY,100+i,101+i,99+i,100+i,50) for i in range(25)]
        compute=features._compute_features_for_instrument
        full=compute(bars=bars,start_date=None,end_date=None)
        tail=compute(bars=bars,start_date=bars[-2].dt_ny,end_date=None)
        self.assertEqual(tail,full[-2:])
        self.assertEqual(tail[-1][9],114.5)
        self.assertEqual(tail[-1][17],2.0)

    def test_tushare_repairs_earlier_changed_adjustments(self):
        with patch.object(job.psycopg,"connect") as connect, patch.object(job.cn,"backfill_daily_features") as fill:
            cursor = connect.return_value.__enter__.return_value.execute.return_value
            cursor.fetchone.return_value = None
            cursor.fetchall.return_value = [(2,D-60*job.DAY)]
            job.cn._repair_features(URL,[1,2])
            fill.assert_called_once_with(URL,instrument_ids=[2],repair_from={2:D-60*job.DAY})

    def test_probe_compares_raw_source_and_factor(self):
        with patch.object(job.psycopg,"connect") as connect, patch.object(job,"probe",return_value=("600000.SH",9.28,17.3774)):
            result = connect.return_value.__enter__.return_value.execute.return_value
            result.fetchall.return_value = [(9.28,17.3774)]
            job.verify_sample(URL,"CN",D)
            result.fetchall.return_value = [(9.28,1.0)]
            with self.assertRaisesRegex(ValueError,"adjustment"):
                job.verify_sample(URL,"CN",D)

    def test_factor_revision_outside_single_benchmark_blocks_cn_append(self):
        client = MagicMock()
        client.query.return_value = [dict(ts_code="600000.SH",trade_date="20261218",adj_factor=17.3771),
                                     dict(ts_code="600519.SH",trade_date="20261218",adj_factor=8.6469)]
        with patch.object(job.psycopg,"connect") as connect:
            rows = connect.return_value.__enter__.return_value.execute.return_value
            rows.fetchall.return_value = [("600000.SH",17.3771),("600519.SH",8.6463)]
            with self.assertRaisesRegex(ValueError,"600519.SH"):
                job.verify_cn_overlap(URL,client,D)
            rows.fetchall.return_value = [("600000.SH",17.3771),("600519.SH",8.6469)]
            job.verify_cn_overlap(URL,client,D)

    def test_shared_failure_prevents_next_market_write(self):
        with patch.dict(os.environ,{"DATABASE_URL":URL}), patch.object(job,"ensure_database",return_value="failed"), \
                patch.object(job.sys,"argv",["runner","Daily","CN"]), patch.object(job,"update") as update:
            with self.assertRaisesRegex(RuntimeError,"Shared maintenance"):
                job.main()
            update.assert_not_called()

    def test_repeat_and_holiday_do_not_download(self):
        with patch.dict(os.environ,{"MASSIVE_API_KEY":"mock"}), \
                patch.object(job,"last_dates",return_value=(D,D,D+20*job.DAY)), \
                patch.object(job.sessions,"require_sessions",return_value=[]), \
                patch.object(job,"probe") as probe, patch.object(job,"child") as child:
            for through in (D,D+job.DAY):
                job.update(URL,"US",through,"Daily")
            child.assert_not_called()
            probe.assert_not_called()
