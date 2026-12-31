from datetime import date
import tempfile
from pathlib import Path
from unittest import TestCase
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.models.tables import ResearchPortfolioRun as Run
from src.research import portfolio_jobs as jobs, portfolio_inputs as inputs
from src.research.portfolio_schemas import PortfolioPlan, PortfolioDetail
from src.research.service import ResearchError
from src.services.portfolio_market import Market, Day, Member


def example(**changes):
    data = dict(name="test", start=date(2020,1,6), end=date(2020,1,7),
        symbols=["AAA"],members=[dict(key=k, name=k, strategy_type=k) for k in ("trend","mean_reversion")])
    return PortfolioPlan(**(data | changes))


class NoEntries:
    def reset(self, i):
        self.index=i

    def open(self, d):
        self.date=d

    def close(self, detail):
        return []


class PortfolioJobsTests(TestCase):
    def test_conflicting_gold_issuer_in_warmup_is_excluded_or_rejected(self):
        db = MagicMock()
        db.execute.return_value.all.return_value = [SimpleNamespace(id=71, share_class_figi="BBG005ZVDK57")]
        plan = example(start=date(2026, 1, 2), end=date(2026, 12, 23))
        self.assertEqual(inputs.identity_exclusions(db, plan), ["BBG005ZVDK57"])
        self.assertEqual(db.execute.call_args.args[1]["last"], date(2025, 5, 8))
        with self.assertRaisesRegex(ValueError, "GOLD"):
            inputs.identity_exclusions(db, plan, [71])
        self.assertEqual(inputs.identity_exclusions(db, plan, [72]), [])
        later = example(start=date(2026, 8, 3), end=date(2026, 12, 23))
        self.assertEqual(inputs.identity_exclusions(db, later, [71]), [])

    def setUp(self):
        engine = create_engine("sqlite://")
        Run.__table__.create(engine)
        self.addCleanup(engine.dispose)
        self.factory=sessionmaker(engine)
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(patch.object(inputs,"storage",return_value=Path(self.temp.name)))
        self.guard=self.enterContext(patch.object(inputs,"guard"))
        self.review=self.enterContext(patch.object(inputs,"review",return_value={"review":"a"*64}))
        self.freeze=self.enterContext(patch.object(inputs,"freeze",return_value="b"*64))
        market=Market()
        market.members=[Member(key,key,[1],NoEntries()) for key in ("trend","mean_reversion")]
        market.days=[Day(date(2020,1,n).toordinal(),0,100.+n,frozenset({1})) for n in (6,7)]
        self.restore=self.enterContext(patch.object(inputs,"restore",return_value=market))

    def submit(self):
        with self.factory.begin() as db:
            return jobs.enqueue(db,example(),"a"*64,"first")["id"]

    def test_search_and_candidate_replay_share_the_candidate_digest(self):
        with self.factory.begin() as db:
            identity=jobs.enqueue(db,example(search=True),"a"*64,"search")["id"]
        self.assertTrue(jobs.process_next(self.factory))
        with self.factory.begin() as db:
            summary=jobs.detail(db,identity)["summary"]
            self.assertEqual(len(summary["candidates"]),14)
            index=next(i for i,c in enumerate(summary["candidates"]) if c["cash"]==.2)
            candidate=jobs.replay(db,identity,"candidate",index)["id"]
        self.assertTrue(jobs.process_next(self.factory))
        with self.factory.begin() as db:
            result=jobs.detail(db,candidate)
            self.assertEqual(result["spec"]["cash_fraction"],.2)
            self.assertTrue(result["summary"]["matched_source"])
            self.assertEqual(result["summary"]["path"],summary["candidates"][index]["path"])

    def test_review_and_dedup(self):
        identity=self.submit()
        self.assertEqual(self.submit(),identity)
        with self.factory.begin() as db:
            with self.assertRaisesRegex(ResearchError,"another portfolio"):
                jobs.enqueue(db,example(capital=20000),"a"*64,"first")
            with self.assertRaisesRegex(ResearchError,"Review"):
                jobs.enqueue(db,example(),"c"*64,"second")
        self.guard.side_effect=ResearchError("sealed_holdout","Sealed",403)
        with self.factory() as db, self.assertRaisesRegex(ResearchError,"Sealed"):
            jobs.detail(db,identity)

    def test_summary_to_full_keeps_frozen_input(self):
        identity=self.submit()
        self.assertTrue(jobs.process_next(self.factory))
        with self.factory.begin() as db:
            detail=PortfolioDetail(**jobs.detail(db,identity))
            self.assertEqual(detail.status,"completed")
            self.assertEqual(detail.summary["metrics"]["total"],0)
            page=jobs.records(db,identity,"daily",1,1,None,None,None)
            self.assertEqual((page["total"],page["items"][0]["date"]),(2,"2020-01-07"))
            with self.assertRaisesRegex(ResearchError,"full detail"):
                jobs.records(db,identity,"fills",0,20,None,None,None)
            other=jobs.replay(db,identity,"repeat")["id"]
        self.assertTrue(jobs.process_next(self.factory))
        self.freeze.assert_called_once()
        with self.factory() as db:
            detail=jobs.detail(db,other)
            self.assertTrue(detail["summary"]["matched_source"])
            self.assertEqual(jobs.records(db,other,"fills",0,20,None,None,None)["total"],0)
            self.assertEqual(detail["source_id"],identity)
            self.assertEqual(detail["persist"],"full")
            self.assertEqual(jobs.detail(db,identity)["persist"],"summary")

    def test_retry_stopped_attempt_and_cancel(self):
        identity=self.submit()
        self.assertTrue(jobs.process_next(self.factory,lambda:True))
        with self.factory.begin() as db:
            self.assertEqual(jobs.detail(db,identity)["error_code"],"worker_stopped")
            other=jobs.replay(db,identity,"retry")["id"]
            self.assertEqual(jobs.cancel(db,other)["status"],"cancelled")
        self.assertFalse(jobs.process_next(self.factory))

    def test_tilted_budget_and_resume_across_cancelled_retry(self):
        from src.research import portfolio_search
        plan=example(search=True)
        candidate=portfolio_search.candidate_plan(plan,["trend","mean_reversion"],.1,"drift",tilt="trend")
        self.assertEqual(candidate.distribution,"custom")
        for actual,expected in zip(candidate.policy().weights,(.3,.6),strict=True):
            self.assertAlmostEqual(actual,expected)
        with self.factory.begin() as db:
            source=jobs.enqueue(db,plan,"a"*64,"source")
            saved=db.get(Run,source["id"])
            saved.status="failed"
            saved.result={"candidates":[{"keys":["trend","mean_reversion"],"cash":0.,"weighting":"drift"}],
                          "trained_folds":[{"year":2024,"keys":["trend","mean_reversion"]}]}
            retry=jobs.replay(db,saved.id,"retry-search")
            jobs.cancel(db,retry["id"])
            third=jobs.replay(db,retry["id"],"third")
            self.assertEqual(db.get(Run,third["id"]).result,saved.result)

    def test_completed_folds_resume_without_reselecting_members(self):
        from src.research import portfolio_search
        market = self.restore.return_value
        market.days = [Day(date(year,1,day).toordinal(),0,100.+day,frozenset({1}))
                       for year in range(2020,2025) for day in (2,3)]
        plan = example(search=True,start=date(2020,1,1),end=date(2024,1,3))
        folds = []
        combined = portfolio_search.rolling_selection(market,plan,lambda i,n:None,save_fold=folds.append)
        self.assertEqual([rows[-1]["year"] for rows in folds],[2023,2024])
        with patch.object(portfolio_search,"shortlist",side_effect=AssertionError("unexpected retraining")):
            resumed = portfolio_search.rolling_selection(market,plan,lambda i,n:None,saved=folds[-1])
        self.assertEqual(resumed[1],combined[1])
        self.assertEqual(resumed[0].daily,combined[0].daily)
        self.assertEqual(resumed[0].fill_hashes,combined[0].fill_hashes)

    def test_walk_forward_replay_freezes_decisions_and_checks_each_held_out_day(self):
        market=self.restore.return_value
        market.days=[Day(date(year,1,day).toordinal(),0,100.+day,frozenset({1}))
                     for year in range(2020,2025) for day in (2,3)]
        plan=example(search=True,start=date(2020,1,1),end=date(2024,1,3))
        with self.factory.begin() as db:
            source=jobs.enqueue(db,plan,"a"*64,"search-rolling")["id"]
        self.assertTrue(jobs.process_next(self.factory))
        with self.factory.begin() as db:
            result=jobs.detail(db,source)["summary"]["rolling"]
            self.assertEqual([d["year"] for d in result["decisions"]],[2023,2024])
            run=jobs.replay(db,source,"full-rolling",rolling=True)["id"]
            with self.assertRaises(ResearchError):
                jobs.replay(db,source,"full-rolling",candidate=0)
        self.assertTrue(jobs.process_next(self.factory))
        with self.factory() as db:
            summary=jobs.detail(db,run)["summary"]
            self.assertTrue(summary["matched_source"])
            self.assertEqual(summary["path"],result["path"])
            self.assertEqual(summary["rows"]["daily"],4)
            self.assertIn("positions",summary["rows"])

    def test_dominated_candidate_cannot_replace_the_tail_or_return_leader(self):
        from src.research.portfolio_search import shortlist
        def row(key,annual,dd,sharpe,tail):
            return dict(keys=[key],metrics=dict(annual=annual,drawdown=dd,sharpe=sharpe,tail05=tail,closed=40))
        gain=row("gain",.20,.12,1.2,-.03)
        risk=row("risk",.12,.05,1.4,-.01)
        dominated=row("dominated",.11,.08,.9,-.02)
        self.assertEqual(shortlist([dominated,risk,gain],explain=True),[gain,risk])
        self.assertEqual(dominated["selection_reason"],"dominated")
        self.assertEqual(risk["selection_reason"],"shortlist")

    def test_momentum_research_preset_only_changes_the_position_budget(self):
        from src.services.strategy_registry import build_strategy_catalog
        from src.services.strategy_research_presets import preset_overrides
        item=next(x for x in build_strategy_catalog() if x["strategy_type"]=="momentum_breakout")
        preset=next(x for x in item["research_presets"] if x["key"]=="smaller_position")
        self.assertEqual(preset_overrides(item["defaults"],preset),{"risk.position_size_pct":.08})
        self.assertEqual(item["defaults"]["risk"]["position_size_pct"],.1)

    def test_changed_fills_are_detected_even_if_equity_is_unchanged(self):
        from src.services.portfolio_engine import Replay
        result = Replay(self.restore.return_value, example().policy()).run()
        initial = jobs.materialize(result, lambda _: None)
        result.fill_hashes[1] = "f"*64
        replay = jobs.materialize(result, lambda _: None)
        self.assertNotEqual(initial["summary"]["path"],replay["summary"]["path"])
        self.assertEqual(jobs.first_difference(initial,replay),"2020-01-07")

    def test_ambiguous_plans_rejected(self):
        for values in (dict(pool="independent",execution="net"),dict(distribution="custom"),dict(limit=0),
                       dict(universe="annual_liquid"),dict(commission_bps=float("nan"))):
            with self.subTest(values=values), self.assertRaises(ValueError):
                example(**values)
