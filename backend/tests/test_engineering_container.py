"""Opt-in real Docker acceptance; never opens the application database or a model turn."""
from datetime import date, timedelta
import json
import os
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch
import numpy as np
import quant_kernel
from src.research.artifact_runtime import REPOSITORY, runner_image, run_container, run_backtest, read_json_output, digest
from src.research import artifact_runtime
from src.research.artifact_dataset import FrozenPipeline
from src.research.service import canonical_hash
from backend.tests import test_native_backtest_kernel as native_helpers


@skipUnless(os.environ.get("QUANT_RUN_ENGINEERING_DOCKER") == "1", "set QUANT_RUN_ENGINEERING_DOCKER=1 for offline-container acceptance")
class EngineeringContainerAcceptance(TestCase):
    @skipUnless(os.environ.get("QUANT_ENGINEERING_TEST_WHEEL"), "set QUANT_ENGINEERING_TEST_WHEEL to an existing frozen Linux wheel")
    def test_frozen_support_market_context_matches_host_native(self):
        from backend.tests.test_native_nine_strategy_golden import NativeNineStrategyGoldenTests
        fixture = NativeNineStrategyGoldenTests(); fixture.setUp()
        dataset, strategy = fixture._support_case()
        strategy["params"]["risk"].update(market_filter_enabled=True, market_filter_symbol="SPY")
        start, end = date(2025, 1, 1), date(2025, 1, 1) + timedelta(days=fixture.SESSION_COUNT - 1)
        wheel = Path(os.environ["QUANT_ENGINEERING_TEST_WHEEL"])
        manifest = read_json_output(wheel.parent / "manifest.json")
        manifest["runner_image"] = runner_image()
        artifact = SimpleNamespace(storage_path=str(wheel), manifest=manifest,
            algorithm_revision=next(item["algorithm_revision"] for item in quant_kernel.catalog() if item["strategy_type"] == "support_resistance"))
        with tempfile.TemporaryDirectory(prefix="quant-sr-frozen-parity-") as temporary, \
                patch.dict(os.environ, {"QUANT_ENGINEERING_ROOT": temporary}):
            root = Path(temporary); frozen = root / "datasets/probe"; chunk = frozen / "0"; chunk.mkdir(parents=True)
            np.save(chunk / "integers.npy", dataset.integers, allow_pickle=False)
            np.save(chunk / "floats.npy", dataset.floats, allow_pickle=False)
            # This synthetic market has no mergers. Frozen inputs require an explicit settlement list.
            (chunk / "sidecar.json").write_text(json.dumps({"merger_settlements": [], **dataset.sidecar}))
            context = {str((start + timedelta(days=index)).toordinal()): [110. if index < 60 else 90., 100.]
                for index in range(fixture.SESSION_COUNT + 1)}
            (frozen / "support-market.json").write_text(json.dumps({"SPY": {"market": context}}))
            hashes = {name: digest(frozen / name) for name in ("0/integers.npy", "0/floats.npy", "0/sidecar.json", "support-market.json")}
            data_manifest = {"requested_date_range": [start.isoformat(), end.isoformat()], "research_warmup_days": 0,
                "support_market_context": {"symbols": ["SPY"]}}
            fingerprint = canonical_hash(hashes)
            (frozen / "metadata.json").write_text(json.dumps({"manifest": data_manifest, "key": "sr-probe", "content_sha256": fingerprint,
                "chunks": ["0"], "hashes": hashes}))
            supplied = {"manifest": data_manifest, "key": "sr-probe", "content_sha256": fingerprint, "artifact_dataset_path": str(frozen)}
            pipeline = FrozenPipeline(supplied, start, end, {})
            shared = next(iter(pipeline)).dataset
            shared.sidecar["support_risk_context"] = pipeline.support_risk_context(strategy["params"]["risk"])
            self.assertNotIn(str((end + timedelta(days=1)).toordinal()), shared.sidecar["support_risk_context"]["market"])
            approved = root / "approved/0"; approved.mkdir(parents=True)
            np.save(approved / "integers.npy", shared.integers, allow_pickle=False)
            np.save(approved / "floats.npy", shared.floats, allow_pickle=False)
            (approved / "sidecar.json").write_text(json.dumps(shared.sidecar))
            config = {"initial_cash": 100000., "commission_bps": 1., "commission_min": 0., "slippage_bps": 1.,
                "thread_count": 1, "start_date": start, "end_date": end}
            expected = quant_kernel.run_backtest(shared, strategy, config)
            actual = run_backtest(artifact, {"directory": approved.parent, "chunks": ["0"]}, strategy,
                {**config, "start_date": start.isoformat(), "end_date": end.isoformat()})
            self.assertGreater(len(expected.signals["action"]), 0)
            for key, value in expected.summary.items():
                if isinstance(value, (int, float)):
                    np.testing.assert_allclose(actual.summary[key], value, rtol=1e-10, atol=1e-10)
                else:
                    self.assertEqual(actual.summary[key], value)
            for group in ("signals", "trades", "equity"):
                for key, values in dict(getattr(expected, group)).items():
                    left, right = np.asarray(values), actual.__dict__[group][key]
                    if left.dtype.kind == "f":
                        np.testing.assert_allclose(right, left, rtol=1e-10, atol=1e-10)
                    else:
                        np.testing.assert_array_equal(right, left)
            print("Frozen SR parity:", json.dumps({"sessions": fixture.SESSION_COUNT, "symbols": fixture.SYMBOL_COUNT,
                "signals": len(expected.signals["action"]), "trades": len(expected.trades["side"]),
                "numeric_tolerance": 1e-10, "discrete_fields": "exact", "snapshot_sha256": fingerprint}, sort_keys=True))

    def test_actual_runtime_isolation_controls(self):
        """Reuse production flags; replace only the trusted entrypoint for this probe."""
        with tempfile.TemporaryDirectory(prefix="quant-isolation-probe-") as temporary:
            root = Path(temporary)
            sentinel = root / "host-sentinel"; sentinel.write_text("host-only probe marker")
            inputs = root / "inputs"; inputs.mkdir(); (inputs / "readonly").write_text("approved input")
            probe = """import json, os, pathlib, socket
results = {}
results['no_credentials'] = not any(name in os.environ for name in ('DATABASE_URL','ALPACA_API_KEY','ALPACA_SECRET_KEY','APCA_API_KEY_ID','APCA_API_SECRET_KEY','OPENAI_API_KEY','MASSIVE_API_KEY','TUSHARE_TOKEN'))
results['no_docker_socket'] = not any(pathlib.Path(path).exists() for path in ('/var/run/docker.sock','/run/docker.sock'))
results['host_file_inaccessible'] = not pathlib.Path(SENTINEL).exists()
for name, path in [('input_read_only','/probe-input/readonly'), ('root_read_only','/quant-root-probe')]:
    try:
        pathlib.Path(path).write_text('write should fail')
    except OSError:
        results[name] = bool(os.statvfs('/probe-input' if name == 'input_read_only' else '/').f_flag & os.ST_RDONLY)
    else:
        results[name] = False
try:
    with socket.create_connection(('1.1.1.1',443), timeout=0.5):
        results['network_disabled'] = False
except OSError:
    results['network_disabled'] = True
pathlib.Path('/output/probe.json').write_text(json.dumps(results))
""".replace("SENTINEL", repr(str(sentinel)))
            original = artifact_runtime.subprocess.Popen
            def run_probe(command, **kwargs):
                if command[:2] == ["docker", "run"]:
                    command = [*command[:-3], "python", "-c", probe]
                return original(command, **kwargs)
            image = runner_image()
            with patch.object(artifact_runtime.subprocess, "Popen", side_effect=run_probe):
                run_container(image=image, operation="probe", mounts=[(inputs, "/probe-input")],
                    output=root / "output", request={}, timeout=30)
            results = read_json_output(root / "output/probe.json")
            self.assertEqual(set(results), {"no_credentials", "no_docker_socket", "host_file_inaccessible",
                "input_read_only", "root_read_only", "network_disabled"})
            self.assertTrue(all(results.values()), results)
            print("Runtime isolation probe:", json.dumps(results, sort_keys=True))

    def test_unregistered_algorithm_build_and_isolated_native_parity(self):
        self._unregistered_algorithm("backtest")

    def test_unregistered_observation_build_and_physical_prefix_parity(self):
        self._unregistered_algorithm("observe_market")

    def _unregistered_algorithm(self, capability):
        with tempfile.TemporaryDirectory(prefix="quant-engineering-acceptance-") as temporary:
            root = Path(temporary)
            source = root / "source"; native = source / "backend/native"
            shutil.copytree(REPOSITORY / "backend/native", native, ignore=shutil.ignore_patterns("build", "*.so", "*.egg-info", "__pycache__"))
            # A new catalog identity exercises pre-registration execution, using a known
            # signal implementation so the expected native ledger is independently available.
            descriptor = native / "src/strategy_descriptor.cpp"
            content = descriptor.read_text()
            start = content.index('        {\n            "trend",')
            end = content.index('\n        },', start) + len('\n        },')
            block = content[start:end].replace('"trend", "Trend Following"', '"engineering_smoke", "Engineering Smoke"')
            descriptor.write_text(content[:start] + block + "\n" + content[start:])
            for path in (native / "src").glob("*.cpp"):
                path.write_text(path.read_text().replace('type == "trend"', '(type == "trend" || type == "engineering_smoke")'))
            tests = source / "backend/tests"; tests.mkdir(parents=True)
            (tests / "test_engineering_candidate.py").write_text("""import unittest
import quant_kernel
class CandidateTests(unittest.TestCase):
    def test_new_algorithm_registered_only_in_candidate(self):
        self.assertIn('engineering_smoke', {x['strategy_type'] for x in quant_kernel.catalog()})
        self.assertEqual(dict(quant_kernel.normalize_strategy('engineering_smoke', {})), dict(quant_kernel.normalize_strategy('trend', {})))
""")
            image = runner_image(); build = root / "build"
            run_container(image=image, operation="build", mounts=[(source, "/source"), (REPOSITORY / "backend/native", "/base-native")], output=build,
                request={"source_hash": "e" * 40, "strategy_type": "engineering_smoke", "required_capability": capability}, timeout=1800)
            manifest = json.loads((build / "manifest.json").read_text()); manifest["runner_image"] = image
            wheel = next(build.glob("quant_kernel-*.whl"))
            artifact = SimpleNamespace(storage_path=str(wheel), manifest=manifest, algorithm_revision=manifest["catalog_entry"]["algorithm_revision"])
            if capability == "observe_market":
                from backend.tests import test_native_nine_strategy_golden as golden
                from src.research.signal_execution import prefix_dataset
                from src.research.artifact_runtime import run_observe
                fixture = golden.NativeNineStrategyGoldenTests(); fixture.setUp()
                _, dataset, strategy = next(case for case in fixture._cases() if case[0] == "trend")
                cutoff = date.fromordinal(int(dataset.integers[0, 3]))
                prefix = prefix_dataset(dataset, cutoff, [1])
                inputs = root / "prefix"; inputs.mkdir()
                np.save(inputs / "integers.npy", prefix.integers, allow_pickle=False)
                np.save(inputs / "floats.npy", prefix.floats, allow_pickle=False)
                (inputs / "sidecar.json").write_text(json.dumps(prefix.sidecar))
                expected = quant_kernel.observe_market(prefix, strategy)["observations"]
                actual = run_observe(artifact, inputs, {**strategy, "strategy_type": "engineering_smoke"})["observations"]
                self.assertTrue(expected); self.assertEqual(len(actual), len(expected))
                for original, candidate in zip(expected, actual):
                    for field in ("symbol", "direction", "event_kind"):
                        self.assertEqual(candidate[field], original[field])
                    self.assertEqual(candidate["event_type"], "engineering_smoke")
                    self.assertAlmostEqual(candidate["metadata"]["strength"]["score"], original["metadata"]["strength"]["score"], places=10)
                self.assertEqual(manifest["capabilities"], ["observe_market"])
                print("Isolated observation parity:", json.dumps({"cutoff": cutoff.isoformat(), "observations": len(actual),
                    "build_id": manifest["build_id"], "wheel_sha256": digest(wheel), "runner_image": image,
                    "future_rows_mounted": 0, "unregistered_type": "engineering_smoke"}, sort_keys=True))
                return
            helper = native_helpers.NativeBacktestKernelTests()
            dataset = helper._dataset(helper._market_days())
            inputs = root / "dataset/0"; inputs.mkdir(parents=True)
            np.save(inputs / "integers.npy", dataset.integers, allow_pickle=False)
            np.save(inputs / "floats.npy", dataset.floats, allow_pickle=False)
            (inputs / "sidecar.json").write_text(json.dumps(dataset.sidecar))
            config = {"initial_cash": 10000., "commission_bps": 1., "commission_min": 0., "slippage_bps": 1.,
                "thread_count": 1, "start_date": "2025-01-01", "end_date": "2025-01-03"}
            params = dict(quant_kernel.normalize_strategy("trend", {}))
            expected = quant_kernel.run_backtest(dataset, {"strategy_id": "test", "strategy_type": "trend", "params": params},
                {**config, "start_date": date(2025, 1, 1), "end_date": date(2025, 1, 3)}, lambda *_: False)
            actual = run_backtest(artifact, {"directory": inputs.parent, "chunks": ["0"]},
                {"strategy_id": "test", "strategy_type": "engineering_smoke", "params": params}, config)
            self.assertEqual(actual.summary, dict(expected.summary))
            for group in ("trades", "equity", "signals"):
                for key, values in dict(getattr(expected, group)).items():
                    np.testing.assert_array_equal(actual.__dict__[group][key], np.asarray(values))
            self.assertNotIn("engineering_smoke", {item["strategy_type"] for item in quant_kernel.catalog()})
