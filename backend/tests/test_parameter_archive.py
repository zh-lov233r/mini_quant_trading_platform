from datetime import date
from types import SimpleNamespace
from unittest import TestCase

from pydantic import ValidationError

from src.api.explorations import ExplorationReview
from src.services.adaptive_research_service import _candidate_aggregate, nondominated_sort
from src.services.parameter_archive import execution_key


class ParameterArchiveTests(TestCase):
    def test_reserved_year_is_independent_of_research_plan_state(self):
        from unittest.mock import patch
        from src.services.research_read_service import reserved_windows, window_sealed
        with patch.dict("os.environ", QUANT_BLIND_YEAR="2098"):
            from src.services.backtest_engine import run_backtest
            with self.assertRaisesRegex(ValueError, "sealed_holdout"):
                run_backtest(None, "unused", date(2097, 12, 31), date(2098, 1, 1))
            self.assertTrue(window_sealed(reserved_windows(), "2097-12-31", "2098-01-01"))
            self.assertFalse(window_sealed(reserved_windows(), "2097-01-01", "2097-12-31"))

    def test_archive_metrics_and_comparable_costs(self):
        from src.services.exploration_catalog import catalog_metrics, comparison_key
        run = SimpleNamespace(summary_metrics=dict(lifecycle_win_rate=.6, payoff_ratio=2.5, capital_utilization=.42))
        data = catalog_metrics(dict(win_rate=.8, profit_factor=6.3), run)
        self.assertEqual([data[k] for k in ("win","payoff","util")], [.6, 2.5, .42])
        exp = SimpleNamespace(spec=dict(strategyType="trend", initialCash=10000), run_manifest={})
        t = SimpleNamespace(params_hash="p", sample_kind="in_sample", window_start="2023-01-01", window_end="2023-12-31",
                            cost_scenario="base", cost_config=dict(commissionBps=1))
        first = comparison_key(t, exp, 1, {})
        t.cost_config["commissionBps"] = 2
        self.assertNotEqual(first, comparison_key(t, exp, 1, {}))
        t.cost_config["commissionBps"] = 1.0
        exp.run_manifest["preparedDataset"] = {"key":"changed"}
        self.assertEqual(first, comparison_key(t, exp, 1, {}))
        exp.spec["universePolicy"] = {"type":"custom"}
        self.assertNotEqual(first, comparison_key(t, exp, 1, {}))

    def test_local_report_requires_published_evidence_and_an_unsealed_batch(self):
        import os
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        from fastapi import HTTPException
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from src.api.explorations import exploration_report
        from src.models.tables import Base, ParameterExploration

        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        with TemporaryDirectory() as folder, Session(engine) as db, patch.dict(os.environ, SRLAB_REPORT_ROOT=folder):
            file = Path(folder) / "study" / "report.html"
            file.parent.mkdir()
            file.write_text("<h1>Test</h1>", encoding="utf-8")
            for key, year, evidence in [("a", 2024, "study/report.html#first"),
                                        ("b", 2025, "study/report.html#second"),
                                        ("c", 2024, "../study/report.html")]:
                db.add(ParameterExploration(key=key * 64, lab={"conditions": {
                    "start": f"{year}-01-01", "end": f"{year}-12-31"}},
                    screening={"lab": {"evidence": evidence}}))
            db.commit()
            response = exploration_report("a" * 64, db)
            self.assertEqual(response.path, file.resolve())
            self.assertIn("sandbox", response.headers["content-security-policy"])
            with self.assertRaises(HTTPException) as denied:
                exploration_report("c" * 64, db)
            self.assertEqual(denied.exception.status_code, 404)
            with patch("src.services.exploration_catalog.sealed_windows",
                       return_value=[(date(2025, 1, 1), date(2025, 12, 31))]):
                with self.assertRaises(HTTPException) as sealed:
                    exploration_report("a" * 64, db)
                self.assertEqual(sealed.exception.status_code, 404)

    def test_native_sweep_is_offline_and_seals_include_warmup(self):
        from unittest.mock import patch
        from fastapi import HTTPException
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from src.api.explorations import Exploration, decide, explorations
        from src.models.tables import Base, ParameterExploration
        from src.services.strategy_registry import build_strategy_catalog

        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        catalog = build_strategy_catalog()
        conditions = {"start": "2025-01-02", "end": "2025-12-31"}
        common = dict(params={}, metrics={"total_return": .12}, ledger="ledger",
                      origins=[{"name": "Example", "batch": "batch", "path": "item.json"}])
        audit = {"validation": "preliminary", "kernel": "native", "params_sha256": "a" * 64, "elapsed": .1}
        with Session(engine) as db:
            db.add(ParameterExploration(key="lab", lab=dict(common, conditions=conditions)))
            for item in catalog:
                strategy = item["strategy_type"]
                revision = item["algorithm_revision"] - int(strategy == "trend")
                db.add(ParameterExploration(key=strategy, lab=dict(common, strategy=strategy, source="native_sweep",
                    audit=audit, conditions=dict(conditions, coverage_start="2024-10-01",
                                                 engine={"strategy_revision": revision}))))
            db.commit()
            rows = {row["id"]: Exploration.model_validate(row) for row in explorations(db)}
            lab = rows.pop("lab")
            self.assertEqual((lab.source, lab.strategy, lab.audit), ("srlab", "support_resistance", {"validation": "unchecked"}))
            self.assertEqual(set(rows), {item["strategy_type"] for item in catalog})
            for strategy, row in rows.items():
                self.assertEqual((row.source, row.strategy, row.decision, row.screening, row.stale),
                                 ("native_sweep", strategy, "pending", None, strategy == "trend"))
                self.assertEqual((row.audit, row.ledger, row.origins), (audit, common["ledger"], common["origins"]))
            force = ExplorationReview(action="force", reason="retest")
            for key in ("lab", "trend"):
                with self.assertRaises(HTTPException) as rejected:
                    decide(key, force, db)
                self.assertEqual(rejected.exception.status_code, 422)
            with patch("src.services.exploration_catalog.sealed_windows",
                       return_value=[(date(2024, 9, 1), date(2024, 10, 1))]):
                self.assertEqual([r["id"] for r in explorations(db)], ["lab"])
                with self.assertRaises(HTTPException) as hidden:
                    decide("trend", ExplorationReview(action="keep"), db)
                self.assertEqual(hidden.exception.status_code, 404)

    def test_import_stores_exactly_one_source_per_record(self):
        from uuid import uuid4
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from backend.utils.import_parameter_explorations import add_records
        from src.models.tables import ParameterExploration

        engine = create_engine("sqlite://")
        ParameterExploration.__table__.create(engine)
        trial_id = uuid4()
        with Session(engine) as db:
            add_records(db, {"a", "b"}, {"a": {"ledger": "example"}}, {"b": str(trial_id)})
            db.flush()
            self.assertEqual(db.get(ParameterExploration, "a").lab["ledger"], "example")
            self.assertEqual(db.get(ParameterExploration, "b").trial_id, trial_id)

    def test_frozen_rejection_needs_matching_ledger_and_shortlist_is_not_a_rejection(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import json
        from backend.utils.srlab_screening import BASE, lab_screenings

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            def write(path, value):
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf8")
            write("selection.json", {"selected": ["E"], "ranking": ["E", "DB"]})
            for stage in "ABC":
                tests = [{"id": "train_F100_1", "hash": "ledger", "eligible": False}] if stage == "A" else []
                write(f"{BASE}/audit/frozen_{stage}.json", {"rule": "gate", "tests": tests})
            write(f"{BASE}/audit/frozen_D.json", {"controls": ["F000"]})
            write("t70-local-01/findings.md", "保持 T70 + D0 原值作为对照 两档成本下均无一超过 B 下一步固定候选 "
                "1%/25% 收益最高 保留 T70 的 0.75%/15%。")
            write("atr-t70-01/report.md", "建议保留 D0")
            write("t70-stability-01/report.md", "保留 ATR14、半宽 0.50、强度 70 作为研究基线")
            lab = {name: {"ledger": "ledger", "metrics": {}, "origins": [
                {"batch": batch, "name": name, "path": f"train_{name}_1.json"}]}
                for batch, name in [("SR r12", "DB"), ("SR r12", "E"), ("transition", "F100"),
                                    ("t70-local-01", "R70r75p15")]}
            results = lab_screenings(root, lab)
            self.assertEqual(results["F100"]["decision"], "reject")
            self.assertEqual(results["DB"]["decision"], "missed")
            self.assertEqual(results["R70r75p15"]["decision"], "keep")
            lab["F100"]["ledger"] = "other"
            with self.assertRaisesRegex(ValueError, "ledger mismatch"):
                lab_screenings(root, lab)

    def test_only_equal_frozen_conditions_match(self):
        def signature(content="price-a", version=1, period=14, slip=5, start=1, level="full", cash=100000, data="pool-a", replay=False):
            t = SimpleNamespace(params={"period": period}, cost_config={"slippageBps": slip},
                sample_kind="in_sample", window_start=date(2024, 1, start), window_end=date(2024, 6, 30))
            e = SimpleNamespace(spec={"strategyType": "support_resistance", "initialCash": cash},
                run_manifest={"preparedDataset": {"key": data, "content_sha256": content}})
            if replay:
                e.run_manifest["frozenReplay"] = {"sourceExperimentId": "original"}
            return execution_key(t, e, {"strategy_revision": 16}, level, version)
        self.assertIsNone(signature(content=None))
        self.assertIsNone(signature(replay=True))
        self.assertEqual(signature(), signature(slip=5.0))
        self.assertEqual(len({signature(), signature(version=2), signature(period=15), signature(slip=6),
            signature(content="price-b"), signature(data="pool-b"), signature(level="summary"),
            signature(start=2), signature(cash=200000)}), 9)

    def test_rejected_match_cannot_win_another_round(self):
        t = SimpleNamespace(status="completed", metrics={"total_return": .8, "exploration": {"decision": "reject"}})
        metrics = _candidate_aggregate(SimpleNamespace(is_baseline=False, trials=[t]))
        ranks = nondominated_sort([("prior", metrics)], [{"metric": "oos_total_return", "direction": "maximize"}])
        self.assertIsNone(ranks["prior"])

    def test_forcing_and_rejecting_require_a_reason(self):
        for action in ("force", "review", "reject"):
            with self.assertRaises(ValidationError):
                ExplorationReview(action=action, reason="  ")
