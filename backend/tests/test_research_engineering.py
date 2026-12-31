from backend.tests.research_fixtures import create_project
from datetime import UTC, datetime, timedelta
import asyncio
import json
import io
import os
from pathlib import Path
import tempfile
import zipfile
from types import SimpleNamespace
from backend.tests.link_fixture import link_fixture
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from src.models.tables import Base, ResearchTopic
from src.research.engineering_models import EngineeringRun, RuntimeArtifact
from src.research.engineering_schemas import EngineeringSpec
from src.research import engineering_service as service
from src.research import artifact_runtime as runtime
from src.research.artifact_trial import metrics_equal, validate_result_scope
from src.research.service import ResearchError
from src.codex.scope import actor
from src.codex.mcp_scope import PLATFORM_TOOLS
from src.research.artifact_dataset import FrozenPipeline
from src.research.service import canonical_hash


class EngineeringBoundaryTests(TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.topic = ResearchTopic(project_id=create_project(self.db), research_kind="new_strategy", title="Candidate", question="Implement a causal algorithm")
        self.db.add(self.topic); self.db.commit()
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.environment = patch.dict(os.environ, {"QUANT_ENGINEERING_ROOT": str(self.root)})
        self.environment.start()

    def tearDown(self):
        self.environment.stop(); self.db.close(); self.engine.dispose(); self.temporary.cleanup()

    def run_row(self):
        identity = str(uuid4())
        path = self.root / "worktrees" / identity
        path.mkdir(parents=True)
        run = EngineeringRun(id=identity, topic_id=self.topic.id, revision=1, spec={}, status="developing",
            worktree_path=str(path), approval_snapshot={"approved_paths": ["backend/native/src", "backend/tests/test_engineering_candidate.py"]})
        self.db.add(run); self.db.flush()
        return run, path

    def test_engineering_file_tools_cannot_escape_or_follow_symlinks(self):
        run, path = self.run_row()
        service.write_file(run, "backend/native/src/example.cpp", "// causal candidate\n")
        self.assertEqual(service.read_file(run, "backend/native/src/example.cpp")["text"], "// causal candidate\n")
        for relative in ("../.env", "/tmp/outside", "backend/src/main.py", "backend/native/src/../../.env", "backend/native/setup.py"):
            with self.assertRaises(ResearchError):
                service.write_file(run, relative, "forbidden")
        link_fixture(path / "backend/native/src/link", self.root)
        with self.assertRaisesRegex(ResearchError, "Symlinks"):
            service.write_file(run, "backend/native/src/link/leak.cpp", "forbidden")

    def test_approval_requires_human_even_with_valid_run_identifier(self):
        token = actor.set({"topic_id": self.topic.id})
        try:
            with self.assertRaisesRegex(ResearchError, "browser"):
                service.approve(self.db, self.topic.id, str(uuid4()), "approval")
        finally:
            actor.reset(token)
        self.assertNotIn("engineering_write_file", PLATFORM_TOOLS)
        self.assertNotIn("engineering_build", PLATFORM_TOOLS)
        self.assertNotIn("engineering_patch_file", PLATFORM_TOOLS)
        self.assertNotIn("engineering_search", PLATFORM_TOOLS)
        self.assertIn("save_engineering_spec", PLATFORM_TOOLS)

    def test_topic_activity_changes_only_on_engineering_state_transitions(self):
        run, _ = self.run_row()
        previous = datetime.now(UTC) - timedelta(days=1)
        self.topic.updated_at = previous
        service.set_status(self.db, run, "developing")
        self.assertEqual(self.topic.updated_at, previous)
        service.set_status(self.db, run, "validating")
        changed = self.topic.updated_at
        self.assertGreater(changed, previous)
        service.set_status(self.db, run, "validating")
        self.assertEqual(self.topic.updated_at, changed)

    def test_runtime_is_bound_to_owner_expiry_and_exact_bytes(self):
        run, _ = self.run_row()
        wheel = self.root / "candidate.whl"; wheel.write_bytes(b"immutable test bytes")
        artifact = RuntimeArtifact(engineering_run_id=run.id, topic_id=self.topic.id, strategy_type="new_candidate",
            algorithm_revision=1, source_commit="a" * 40, artifact_sha256=runtime.digest(wheel), storage_path=str(wheel),
            manifest={"catalog_entry": {}}, expires_at=datetime.now(UTC) + timedelta(days=1))
        self.db.add(artifact); self.db.flush()
        self.assertEqual(runtime.require_artifact(self.db, artifact.id, self.topic.id), artifact)
        with self.assertRaisesRegex(ResearchError, "another"):
            runtime.require_artifact(self.db, artifact.id, str(uuid4()))
        artifact.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        with self.assertRaisesRegex(ResearchError, "expired"):
            runtime.require_artifact(self.db, artifact.id)
        artifact.expires_at = None
        self.assertEqual(runtime.require_artifact(self.db, artifact.id), artifact)
        wheel.write_bytes(b"tampered")
        with self.assertRaisesRegex(ResearchError, "hash"):
            runtime.require_artifact(self.db, artifact.id)

    def test_artifact_execution_gates_even_reusable_snapshot_and_full_verification(self):
        from src.research import artifact_trial
        from src.services.market_data_maintenance_service import load_market_data_maintenance_state, MarketDataMaintenanceError
        state = load_market_data_maintenance_state(self.db)
        state.validation_scope = 'forward_only'
        experiment = SimpleNamespace(id=uuid4(), research_topic_id=self.topic.id, spec={'name':'Scope fixture'},
            run_manifest={'runtimeArtifactId':'fixture', 'universe':{'instrumentIds':[1]},
                'approved_input_fingerprint':'approved'})
        for status, approved, verification, allowed in [('ready', True, None, True),
                ('failed', True, None, False), ('ready', True, 'verification', False),
                ('ready', False, None, False)]:
            with self.subTest(status=status, approved=approved, verification=verification):
                state.status = status
                experiment.run_manifest['approved_input_fingerprint'] = 'approved' if approved else None
                with patch.object(artifact_trial, 'require_artifact', return_value=SimpleNamespace(strategy_type='mean_reversion')), \
                        patch.object(artifact_trial, 'prepared_for_experiment', side_effect=RuntimeError('snapshot reached')) as prepare:
                    with self.assertRaisesRegex(RuntimeError if allowed else MarketDataMaintenanceError,
                            'snapshot reached' if allowed else 'failed|full validation'):
                        artifact_trial.execute_trial(self.db, SimpleNamespace(params={}), experiment, verification_id=verification)
                    self.assertEqual(prepare.call_count, 1 if allowed else 0)

    def test_unique_patch_can_edit_large_native_file_without_arbitrary_paths(self):
        run, root = self.run_row()
        path = root / "backend/native/src/backtest_kernel.cpp"; path.parent.mkdir(parents=True)
        path.write_text("// prefix\n" * 15000 + "unique_old_fragment\n")
        service.patch_file(run, "backend/native/src/backtest_kernel.cpp", "unique_old_fragment", "unique_new_fragment")
        self.assertTrue(path.read_text().endswith("unique_new_fragment\n"))
        for old in ("", "// prefix", "missing"):
            with self.assertRaises(ResearchError):
                service.patch_file(run, "backend/native/src/backtest_kernel.cpp", old, "changed")

    def test_literal_search_is_bounded_and_rejects_forbidden_paths(self):
        run, root = self.run_row()
        service.write_file(run, "backend/native/src/search.cpp", "first\na+b literal\na+b repeated\n")
        result = service.search(run, "a+b", max_results=1)
        self.assertEqual(result["matches"], [{"path": "backend/native/src/search.cpp", "line": 2, "text": "a+b literal"}])
        self.assertTrue(result["truncated"])
        self.assertEqual(service.search(run, "a.b")["matches"], [])
        for path in ("../.env", "backend/native/src/.env.local", "backend/src/core/db.py"):
            with self.assertRaises(ResearchError):
                service.search(run, "secret", path)
        link_fixture(root / "backend/native/src/link.cpp", self.root / "outside.cpp")
        with self.assertRaisesRegex(ResearchError, "Symlinks"):
            service.search(run, "secret")

    def test_container_receives_no_credentials_or_network_and_only_fixed_command(self):
        class Process:
            returncode = 0
            def poll(self): return 0
        with tempfile.TemporaryDirectory() as output, patch.dict(os.environ, {"DATABASE_URL": "secret", "ALPACA_SECRET_KEY": "secret"}), \
                patch.object(runtime.subprocess, "Popen", return_value=Process()) as spawn:
            runtime.run_container(image="sha256:test", operation="normalize", mounts=[], output=output, request={})
        command = spawn.call_args.args[0]
        self.assertIn("--network=none", command)
        self.assertIn("--read-only", command)
        self.assertIn("--cap-drop=ALL", command)
        self.assertNotIn("DATABASE_URL", spawn.call_args.kwargs["env"])
        self.assertNotIn("ALPACA_SECRET_KEY", spawn.call_args.kwargs["env"])
        self.assertEqual(command[-3:], ["python", "/opt/quant/backend/src/research/engineering_container.py", "normalize"])

    def test_container_failure_rejects_replaced_log_without_reading_host_file(self):
        class Process:
            returncode = 1
            def poll(self): return 1
        with tempfile.TemporaryDirectory() as output:
            secret = self.root / "host-only"; secret.write_text("HOST_SECRET_MUST_NOT_LEAK")
            def replace_log(*args, **kwargs):
                log = Path(output, "execution.log")
                if os.name == "nt":
                    # Windows denies replacement of the open log. Reject a linked sibling too.
                    with self.assertRaises(PermissionError):
                        log.unlink()
                    link_fixture(Path(output, "linked"), secret)
                else:
                    log.unlink()
                    log.symlink_to(secret)
                return Process()
            with patch.object(runtime.subprocess, "Popen", side_effect=replace_log):
                with self.assertRaises(ResearchError) as caught:
                    runtime.run_container(image="sha256:test", operation="build", mounts=[], output=output, request={})
            self.assertEqual(caught.exception.code, "invalid_runtime_output")
            self.assertNotIn("HOST_SECRET", str(caught.exception))

    def test_container_results_reject_fifo_before_any_blocking_read(self):
        with tempfile.TemporaryDirectory() as output:
            fifo = Path(output, "manifest.json")
            if os.name == "nt":
                link_fixture(fifo, self.root)
            else:
                os.mkfifo(fifo)
            with self.assertRaises(ResearchError):
                runtime.check_outputs(output)
            with self.assertRaises(ResearchError):
                runtime.read_json_output(fifo)
            if os.name == "nt":
                fifo.rmdir()
            else:
                fifo.unlink()
                fifo.symlink_to(self.root / "missing-host-file")
            with self.assertRaises(ResearchError):
                runtime.read_json_output(fifo)

    def test_result_array_header_cannot_allocate_beyond_actual_archive_bytes(self):
        import numpy as np
        header = io.BytesIO()
        np.lib.format.write_array_header_1_0(header, {"descr": "<f8", "fortran_order": False, "shape": (10**12,)})
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("equity/cash.npy", header.getvalue())
        payload.seek(0)
        with zipfile.ZipFile(payload) as archive:
            with self.assertRaisesRegex(ResearchError, "shape"):
                runtime.validate_result_archive(archive)

    def test_verification_compares_each_authoritative_numeric_metric(self):
        self.assertTrue(metrics_equal({"total_return": .1, "trade_count": 2}, {"total_return": .1, "trade_count": 2}))
        self.assertFalse(metrics_equal({"total_return": .1, "trade_count": 2}, {"total_return": .1, "trade_count": 3}))
        self.assertFalse(metrics_equal({"total_return": .1}, {"total_return": float("nan")}))

    def test_runtime_result_cannot_escape_approved_instruments_or_input_sessions(self):
        result = SimpleNamespace(signals={"instrument_id": [7], "timestamp_us": [100]},
            trades={"instrument_id": [7], "signal_timestamp_us": [100], "execution_timestamp_us": [200],
                "execution_date_ordinal": [2]}, equity={"timestamp_us": [100, 200]},
            universe_membership={"date_ordinal": [1, 2]})
        validate_result_scope(result, {7}, {100, 200}, {1, 2})
        for group, field, invalid in ((result.signals, "instrument_id", [8]),
                (result.trades, "instrument_id", [8]), (result.signals, "timestamp_us", [99]),
                (result.trades, "signal_timestamp_us", [99]), (result.trades, "execution_timestamp_us", [300]),
                (result.equity, "timestamp_us", [300]), (result.trades, "execution_date_ordinal", [3]),
                (result.universe_membership, "date_ordinal", [3])):
            with self.subTest(field=field, invalid=invalid):
                previous = group[field]
                group[field] = invalid
                with self.assertRaises(ResearchError) as caught:
                    validate_result_scope(result, {7}, {100, 200}, {1, 2})
                self.assertEqual(caught.exception.code, "invalid_runtime_result_scope")
                group[field] = previous

    def test_queued_verification_does_not_compute_after_approved_deadline(self):
        from src.research import artifact_trial
        from src.research.engineering_models import ArtifactVerification
        from src.models.tables import ResearchPlan, ExperimentCandidate, ResearchExperiment, ExperimentTrial
        verification = SimpleNamespace(id=str(uuid4()), plan_id="plan", candidate_id=str(uuid4()),
            experiment_id=str(uuid4()), source_trial_id=str(uuid4()), status="queued", error_code=None)
        candidate = SimpleNamespace(aggregate_metrics={})
        plan = SimpleNamespace(spec={"stop_policy": {"maxDurationSeconds": 60}}, snapshot={},
            approved_at=datetime.now(UTC) - timedelta(hours=1))
        objects = {ArtifactVerification: verification, ResearchPlan: plan, ExperimentCandidate: candidate,
            ResearchExperiment: SimpleNamespace(), ExperimentTrial: SimpleNamespace()}
        session = MagicMock(); session.__enter__.return_value = session
        session.scalar.return_value = verification; session.get.side_effect = lambda model, _: objects[model]
        with patch.object(artifact_trial, "SessionLocal", return_value=session), patch.object(artifact_trial, "execute_trial") as execute:
            self.assertTrue(artifact_trial.process_next_verification())
        execute.assert_not_called()
        self.assertEqual(verification.status, "failed")
        self.assertEqual(candidate.aggregate_metrics["verification"]["error_code"], "time_budget_exceeded")

    def test_orphaned_artifact_trial_blocks_and_explicit_retry_reserves_another_attempt(self):
        from datetime import date
        from src.models.tables import ResearchPlan, ResearchStep, ResearchExperiment, ExperimentTrial
        from src.research import artifact_trial
        from src.research.budgets import counts_by_plan
        from src.services import research_experiment_service as experiments
        plan = ResearchPlan(topic_id=self.topic.id, revision=1, approved_at=datetime.now(UTC),
            spec={"search_policy": {"maxTrials": 3}}, snapshot={"holdout_reserved": 0, "verification_reserved": 0})
        experiment = ResearchExperiment(research_topic_id=self.topic.id, idempotency_key="interrupted-test",
            status="running", run_manifest={"runtimeArtifactId": "candidate-runtime"})
        self.db.add_all([plan, experiment]); self.db.flush()
        step = ResearchStep(topic_id=self.topic.id, plan_id=plan.id, sequence=1, step_type="experiment", executor_type="quant",
            status="running", experiment_id=experiment.id)
        trial = ExperimentTrial(experiment_id=experiment.id, ordinal=1, trial_key="trial", sample_kind="out_of_sample",
            cost_scenario="base", params_hash="params", window_start=date(2025, 1, 1), window_end=date(2025, 1, 3), status="running", attempt=1)
        self.db.add_all([step, trial]); self.topic.current_plan_id = plan.id; self.topic.status = "running"
        self.db.commit(); trial_id, plan_id, topic_id, step_id = str(trial.id), plan.id, self.topic.id, step.id
        with patch.object(experiments, "SessionLocal", return_value=self.db), patch.object(runtime, "stop_container") as stop:
            self.assertEqual(experiments.recover_orphaned_trials(), 1)
        stop.assert_called_once_with("quant-artifact-trial-" + trial_id)
        trial = self.db.get(ExperimentTrial, UUID(trial_id))
        self.assertEqual(trial.status, "failed")
        self.assertEqual(self.db.get(ResearchStep, step_id).status, "blocked")
        self.assertEqual(self.db.get(ResearchTopic, topic_id).status, "waiting_user")
        with self.assertRaisesRegex(ResearchError, "browser"):
            artifact_trial.retry_interrupted_trial(self.db, topic_id, trial_id, "no-human")
        token = actor.set({"human": True})
        try:
            with patch.object(artifact_trial, "require_artifact"):
                result = artifact_trial.retry_interrupted_trial(self.db, topic_id, trial_id, "retry")
                self.db.commit()
                self.assertEqual(result["next_attempt"], 2)
                self.assertEqual(sum(counts_by_plan(self.db, [plan_id])[0][plan_id].values()), 2)
                self.assertEqual(self.db.get(ResearchTopic, topic_id).status, "running")
                self.assertEqual(artifact_trial.retry_interrupted_trial(self.db, topic_id, trial_id, "retry"), result)
        finally:
            actor.reset(token)

    def test_spec_rejects_arbitrary_files_and_does_not_require_registered_strategy(self):
        value = dict(name="Candidate", strategy_type="not_yet_registered", rules="Use yesterday's completed close and a causal threshold.",
            acceptance_criteria=["fills at the next session open"], base_commit="a" * 40,
            parameter_contract={"type": "object", "properties": {"signal": {"type": "object"}}},
            required_features=["close"], research_plan={"strategy_type": "not_yet_registered"}, model="test", effort="low")
        spec = EngineeringSpec.model_validate(value)
        self.assertIsNone(spec.turn_timeout_seconds)
        from src.workers.engineering_worker import params
        run = SimpleNamespace(spec=spec.model_dump(), id="run", generation=1, dispatch_id="dispatch")
        with patch("src.workers.engineering_worker.profile_config", return_value={}):
            config = params(SimpleNamespace(cwd=self.root), run)
        engineering = config["config"]["mcp_servers"]["quant_engineering"]
        self.assertEqual(engineering["env"]["QUANT_ENGINEERING_ROOT"], str(self.root))
        self.assertIn("engineering_patch_file", engineering["enabled_tools"])
        self.assertEqual(engineering["tools"], {name: {"approval_mode": "approve"}
            for name in engineering["enabled_tools"]})
        with self.assertRaises(ValueError):
            EngineeringSpec.model_validate({**value, "allowed_paths": ["backend"]})
        with self.assertRaises(ValueError):
            EngineeringSpec.model_validate({**value, "allowed_paths": ["backend/native/setup.py"]})

    def test_each_engineering_dispatch_starts_a_fresh_scoped_mcp_thread(self):
        from src.workers import engineering_worker as worker_module
        spec = EngineeringSpec(name="Candidate", strategy_type="candidate", rules="Observe only the completed close without future data.",
            acceptance_criteria=["causal observation"], base_commit="a" * 40,
            parameter_contract={"type": "object", "properties": {"signal": {"type": "object"}}},
            required_features=["close"], research_plan={"strategy_type": "candidate"}, model="test", effort="low", max_turns=2)
        run, path = self.run_row(); run.spec = spec.model_dump(mode='json')
        run.approved_at = datetime.now(UTC); run.thread_id = 'previous-thread'; self.db.commit()
        identity = run.id; starts = []
        class Server:
            cwd = path
            def __init__(self): self.events = asyncio.Queue()
            async def request(self, method, params, **kwargs):
                if method == 'thread/start':
                    starts.append(params); return {'thread': {'id': f'thread-{len(starts)}'}}
                if method == 'mcpServerStatus/list':
                    return {'data': [{'name': 'quant_engineering', 'tools': dict.fromkeys(worker_module.TOOLS)}]}
                if method == 'turn/start':
                    self.events.put_nowait({'method': 'turn/completed', 'params': {'threadId': params['threadId'], 'turn': {'status': 'completed'}}})
                    return {'turn': {'id': 'remote-turn'}}
                raise AssertionError(method)
        async def exercise():
            worker = worker_module.EngineeringWorker(Server())
            await worker.execute(identity); await worker.execute(identity)
        with patch.object(worker_module, 'SessionLocal', lambda: Session(self.engine)), \
                patch.object(worker_module, 'check_thread'), patch.object(service, 'worktree', return_value=path):
            asyncio.run(exercise())
        self.assertEqual(len(starts), 2)
        self.assertTrue(all('threadId' not in item for item in starts))
        scopes = [item['config']['mcp_servers']['quant_engineering']['env']['QUANT_ENGINEERING_DISPATCH_ID'] for item in starts]
        self.assertNotEqual(scopes[0], scopes[1])

    def test_frozen_data_rejects_tampering_and_excludes_future_rows(self):
        from datetime import date
        import numpy as np
        from backend.tests import test_native_backtest_kernel as native_helpers
        helper = native_helpers.NativeBacktestKernelTests()
        dataset = helper._dataset(helper._market_days())
        directory = self.root / "datasets" / str(uuid4()); chunk = directory / "0"; chunk.mkdir(parents=True)
        np.save(chunk / "integers.npy", dataset.integers, allow_pickle=False)
        np.save(chunk / "floats.npy", dataset.floats, allow_pickle=False)
        (chunk / "sidecar.json").write_text(json.dumps(dataset.sidecar | {"corporate_actions": [["2025-01-03", 1, 2.0]],
            "merger_settlements": [{"date": "2025-01-02", "price": 15.0},
                                   {"date": "2025-01-03", "price": 30.0}]}))
        hashes = {"0/" + filename: runtime.digest(chunk / filename) for filename in ("integers.npy", "floats.npy", "sidecar.json")}
        context_file = directory / "support-market.json"
        context_file.write_text(json.dumps({"SPY": {"market": {str(date(2025, 1, day).toordinal()): [100, 90] for day in (1, 2, 3)}}}))
        hashes["support-market.json"] = runtime.digest(context_file)
        benchmark = {"symbol": "SPY", "instrument_id": 29899, "price_basis": "forward_adjusted_close",
            "windows": [["2025-01-01", "2025-01-03"]],
            "closes": [[f"2025-01-0{day}", 100 + day] for day in (1, 2, 3)]}
        benchmark_file = directory / "benchmark.json"
        benchmark_file.write_text(json.dumps(benchmark))
        hashes["benchmark.json"] = runtime.digest(benchmark_file)
        manifest = {"requested_date_range": ["2025-01-01", "2025-01-03"], "research_warmup_days": 0,
            "support_market_context": {"symbols": ["SPY"]},
            "benchmark": {key: value for key, value in benchmark.items() if key != "closes"}}
        metadata = {"chunks": ["0"], "hashes": hashes, "content_sha256": canonical_hash(hashes), "manifest": manifest, "key": "frozen"}
        (directory / "metadata.json").write_text(json.dumps(metadata))
        supplied = {"artifact_dataset_path": str(directory), "manifest": manifest, "key": "frozen", "content_sha256": metadata["content_sha256"]}
        with patch("src.research.artifact_dataset.perf_counter", side_effect=[0., .015, .020, .032]):
            pipeline = FrozenPipeline(supplied, date(2025, 1, 1), date(2025, 1, 2), {})
            pieces = list(pipeline)
        self.assertEqual(pipeline.performance["frozen_input_verify_ms"], 15.0)
        self.assertEqual(pipeline.performance["chunk_load_ms"], [{"cache_hit": True, "load_ms": 12.0}])
        self.assertEqual(len(pieces), 1)
        self.assertEqual(pipeline.loaded_symbols, {'AAA', 'BBB'})
        self.assertLessEqual(int(pieces[0].dataset.integers[:, 3].max()), date(2025, 1, 2).toordinal())
        self.assertEqual(pieces[0].dataset.sidecar["corporate_actions"], [])
        self.assertEqual(pieces[0].dataset.sidecar["merger_settlements"], [{"date": "2025-01-02", "price": 15.0}])
        context = pipeline.support_risk_context({"market_filter_enabled": True, "market_filter_symbol": "SPY"})
        self.assertEqual(set(context["market"]), {str(date(2025, 1, day).toordinal()) for day in (1, 2)})
        with self.assertRaisesRegex(ResearchError, "outside"):
            pipeline.support_risk_context({"market_filter_enabled": True, "market_filter_symbol": "QQQ"})
        self.assertEqual(pipeline.benchmark_input("SPY")["closes"], [["2025-01-01", 101], ["2025-01-02", 102]])
        self.assertNotIn(29899, set(pieces[0].dataset.integers[:, 0]))
        with self.assertRaisesRegex(ValueError, "frozen approved"):
            pipeline.benchmark_input("QQQ")
        benchmark_file.write_text("{}")
        with self.assertRaisesRegex(ResearchError, "content changed"):
            FrozenPipeline(supplied, date(2025, 1, 1), date(2025, 1, 2), {})

    def test_frozen_geometry_requires_live_trial_approved_hash_and_unsealed_warmup(self):
        from datetime import date
        from src.models.tables import ExperimentTrial, ResearchExperiment, ResearchPlan, ResearchStep
        from src.research.artifact_dataset import authorize_geometry_trial
        from src.services.prepared_dataset_service import prepared_dataset_key
        start, end = date(2025, 1, 1), date(2025, 2, 1)
        plan = ResearchPlan(topic_id=self.topic.id, revision=1, approved_at=datetime.now(UTC), spec={}, snapshot={})
        exp = ResearchExperiment(research_topic_id=self.topic.id, idempotency_key='geometry', status='running')
        self.db.add_all([plan, exp]); self.db.flush()
        self.topic.current_plan_id = plan.id
        step = ResearchStep(topic_id=self.topic.id, plan_id=plan.id, sequence=1, step_type='experiment',
            executor_type='quant', status='running', experiment_id=exp.id)
        run_id = uuid4()
        trial = ExperimentTrial(experiment_id=exp.id, ordinal=1, trial_key='test', sample_kind='in_sample',
            cost_scenario='base', params_hash='params', window_start=start, window_end=end, status='running',
            backtest_run_id=run_id, params={'risk':{}}, attempt=1)
        manifest = {'date_range':['2024-01-01','2025-02-01'], 'research_scope_fingerprint':'approved'}
        prepared = {'manifest':manifest, 'key':prepared_dataset_key(manifest), 'content_sha256':'frozen',
            'artifact_dataset_path':str(self.root / 'datasets' / str(exp.id))}
        exp.run_manifest = {'approved_input_fingerprint':'approved','preparedDataset':prepared}
        self.db.add_all([step, trial]); self.db.commit()
        def check(source=prepared):
            authorize_geometry_trial(self.db, trial.id, run_id, source, start, end, {'risk':{}})
        check()
        with self.assertRaisesRegex(ResearchError, 'differs'):
            check({**prepared, 'content_sha256':'other'})
        self.topic.current_plan_id = None
        self.db.commit()
        with self.assertRaisesRegex(ResearchError, 'current approved'):
            check()
        self.topic.current_plan_id = plan.id
        plan.spec = {'sealed_holdout':{'startDate':'2024-06-01','endDate':'2024-06-30'}}
        self.db.commit()
        with self.assertRaisesRegex(ResearchError, 'sealed'):
            check()

    def test_frozen_chunks_preserve_native_dictionary_identity(self):
        from datetime import date
        import numpy as np
        import quant_kernel
        from backend.tests.test_native_backtest_kernel import NativeBacktestKernelTests
        helper = NativeBacktestKernelTests()
        days = helper._market_days()
        del days[0][1]['BBB']
        del days[1][1]['AAA']
        dataset = helper._dataset(days)
        directory = self.root / 'datasets' / str(uuid4())
        hashes = {}
        for index, selected in enumerate((dataset.integers[:, 3] == date(2025, 1, 1).toordinal(),
                dataset.integers[:, 3] > date(2025, 1, 1).toordinal())):
            folder = directory / str(index); folder.mkdir(parents=True)
            np.save(folder / 'integers.npy', np.asfortranarray(dataset.integers[selected]), allow_pickle=False)
            np.save(folder / 'floats.npy', np.asfortranarray(dataset.floats[selected]), allow_pickle=False)
            (folder / 'sidecar.json').write_text(json.dumps(dataset.sidecar | {'merger_settlements': []}))
            for filename in ('integers.npy', 'floats.npy', 'sidecar.json'):
                hashes[f'{index}/{filename}'] = runtime.digest(folder / filename)
        manifest = {'requested_date_range': ['2025-01-01', '2025-01-03'], 'research_warmup_days': 0}
        metadata = {'chunks': ['0', '1'], 'hashes': hashes, 'content_sha256': canonical_hash(hashes),
            'manifest': manifest, 'key': 'frozen'}
        (directory / 'metadata.json').write_text(json.dumps(metadata))
        supplied = {'artifact_dataset_path': str(directory), 'manifest': manifest,
            'key': 'frozen', 'content_sha256': metadata['content_sha256']}
        options = {'initial_cash': 100000, 'start_date': date(2025, 1, 1), 'end_date': date(2025, 1, 3)}
        expected = quant_kernel.run_backtest(dataset, helper._runtime(), options)
        session = quant_kernel.create_backtest_session(helper._runtime(), options)
        for chunk in FrozenPipeline(supplied, options['start_date'], options['end_date'], {}):
            session.consume(chunk.dataset)
        helper._assert_results_equal(expected, session.finish())

    def test_auxiliary_market_symbols_include_approved_grid_and_original_baseline(self):
        from src.research.artifact_dataset import support_market_symbols
        manifest = {"strategyType": "support_resistance", "baseParams": {"risk": {"market_filter_enabled": False, "market_filter_symbol": "SPY"}},
            "baseline": {"strategy_type": "support_resistance", "params": {"risk": {"market_filter_enabled": True, "market_filter_symbol": "DIA"}}}}
        plan = {"parameter_space": {"risk.market_filter_enabled": [False, True], "risk.market_filter_symbol": ["QQQ", "SPY"]}}
        self.assertEqual(support_market_symbols(manifest, plan, [{"risk": {"market_filter_enabled": True, "market_filter_symbol": "IWM"}}]),
            ["DIA", "IWM", "QQQ", "SPY"])
        self.assertEqual(support_market_symbols({**manifest, "strategyType": "new_algorithm"}, plan, []), ["DIA"])
        self.assertEqual(support_market_symbols({**manifest, "baseline": None}, {}, []), [])

    def test_snapshot_checks_sealed_dates_in_actual_warmup_coverage(self):
        from datetime import date, timedelta
        from src.research import artifact_dataset
        experiment = SimpleNamespace(id=str(uuid4()), run_manifest={"universe": {"instrumentIds": [1]}},
            spec={"strategyType": "trend", "inSample": {"startDate": "2025-01-01", "endDate": "2025-02-01"},
                "outOfSample": {"startDate": "2025-02-02", "endDate": "2025-03-01"}})
        with patch("src.services.strategy_registry.strategy_data_requirements", return_value=SimpleNamespace(history_length=20)), \
                patch.object(artifact_dataset, "artifact_catalog") as candidate, \
                patch.object(artifact_dataset, "guard_window", side_effect=ResearchError("sealed_holdout", "sealed")) as guard:
            with self.assertRaisesRegex(ResearchError, "sealed"):
                artifact_dataset.prepared_for_experiment(self.db, experiment)
        candidate.assert_not_called()
        guard.assert_called_once_with(self.db, date(2025, 1, 1) - timedelta(days=400), date(2025, 3, 1))

    def test_reused_snapshot_rechecks_seal_for_data_and_auxiliary_warmup(self):
        from datetime import date
        from src.research import artifact_dataset
        identity = str(uuid4())
        experiment = SimpleNamespace(id=identity, run_manifest={})
        directory = self.root / 'datasets' / identity; directory.mkdir(parents=True)
        manifest = {'date_range': ['2024-01-01', '2025-03-01'],
            'support_market_context': {'source_date_range': ['2022-05-11', '2025-03-01']}}
        (directory / 'metadata.json').write_text(json.dumps({'manifest': manifest, 'key': 'frozen', 'content_sha256': 'hash'}))
        with patch.object(artifact_dataset, 'guard_window', side_effect=[None, ResearchError('sealed_holdout', 'sealed')]) as guard:
            with self.assertRaisesRegex(ResearchError, 'sealed'):
                artifact_dataset.prepared_for_experiment(self.db, experiment)
        self.assertEqual([call.args[1:] for call in guard.call_args_list], [
            (date(2024, 1, 1), date(2025, 3, 1)), (date(2022, 5, 11), date(2025, 3, 1))])
        self.assertNotIn('preparedDataset', experiment.run_manifest)

    def test_approval_freezes_design_analysis_configuration_and_is_idempotent(self):
        spec = EngineeringSpec(name="Draft", strategy_type="new_algorithm", rules="Trade only after a completed session using a causal threshold.",
            acceptance_criteria=["next-session fills"], base_commit="a" * 40,
            parameter_contract={"type": "object", "properties": {"signal": {"type": "object"}}},
            required_features=["close"], research_plan={"strategy_type": "new_algorithm"}, model="test", effort="low")
        frozen = {"spec": {"search_policy": {"maxRounds": 3}}, "universe": {"instrumentIds": [1, 2]}}
        token = actor.set({"human": True})
        try:
            with patch.object(service, "git", return_value="a" * 40), \
                    patch.object(service.research, "validate_engineering_research_plan", return_value=frozen), \
                    patch("src.codex.service.validate_model", return_value={}), \
                    patch.object(service, "runner_image", return_value="sha256:approved"):
                saved = service.save_spec(self.db, self.topic.id, spec, "save")
                self.db.commit()
                repeated = service.save_spec(self.db, self.topic.id, spec, "save")
                self.assertEqual(saved["id"], repeated["id"])
                approved = service.approve(self.db, self.topic.id, saved["id"], "approve")
                self.db.commit()
                self.assertEqual(approved["status"], "queued")
                self.assertEqual(service.approve(self.db, self.topic.id, saved["id"], "approve"), approved)
                run = self.db.get(EngineeringRun, saved["id"])
                self.assertEqual(run.approval_snapshot["research_plan"]["universe"], {"instrumentIds": [1, 2]})
                self.assertTrue(run.approval_snapshot["analysis_config_id"])
                self.assertIsNone(run.thread_id)
        finally:
            actor.reset(token)
