"""Fixed container entrypoint. Input never chooses a command or host path."""
from datetime import date
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace


def execute(command, *, env=None):
    subprocess.run(command, check=True, env=env)


def install(wheel, target="/tmp/site"):
    execute([sys.executable, "-m", "pip", "install", "--no-index", "--no-deps", "--target", target, str(wheel)])
    sys.path.insert(0, target)


def main(operation):
    request = json.loads(Path("/request/request.json").read_text())
    output = Path("/output")
    if operation == "reference":
        import quant_kernel
        from backend.tests.test_native_nine_strategy_golden import NativeNineStrategyGoldenTests
        helper = NativeNineStrategyGoldenTests(); helper.setUp()
        strategies = {name: helper._fingerprint(quant_kernel.run_backtest(dataset, runtime,
            {"initial_cash": 100000., "commission_bps": 0., "commission_min": 0., "slippage_bps": 0.}))
            for name, dataset, runtime in helper._cases()}
        Path("/tmp/reference.json").write_text(json.dumps({"seed": helper.SEED, "strategies": strategies}))
        return
    if operation == "regressions":
        import unittest
        from backend.tests import test_native_backtest_kernel
        from backend.tests.test_native_nine_strategy_golden import NativeNineStrategyGoldenTests
        NativeNineStrategyGoldenTests.GOLDEN_PATH = Path("/tmp/reference.json")
        original_cases = NativeNineStrategyGoldenTests._cases
        NativeNineStrategyGoldenTests._cases = lambda self: (case for case in original_cases(self) if case[0] != request["strategy_type"])
        suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromModule(test_native_backtest_kernel),
            unittest.defaultTestLoader.loadTestsFromTestCase(NativeNineStrategyGoldenTests)])
        result = unittest.TextTestRunner(verbosity=1).run(suite)
        if not result.wasSuccessful():
            raise RuntimeError("Native execution invariants or unchanged algorithm ledgers regressed")
        return
    if operation == "build":
        # Reference ledgers are built from the approved source on the same compiler/
        # architecture; historical macOS byte hashes are not Linux build references.
        shutil.copytree("/base-native", "/tmp/baseline")
        execute([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "--wheel-dir", "/tmp/basewheels", "/tmp/baseline"])
        install(next(Path("/tmp/basewheels").glob("quant_kernel-*.whl")), "/tmp/basesite")
        reference_environment = {**os.environ, "PYTHONPATH": "/tmp/basesite:/opt/quant/backend:/opt/quant"}
        execute([sys.executable, __file__, "reference"], env=reference_environment)
        shutil.copytree("/source/backend/native", "/tmp/native")
        environment = {**os.environ, "QUANT_KERNEL_BUILD_ID": request["source_hash"], "PYTHONDONTWRITEBYTECODE": "1"}
        execute([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "--wheel-dir", "/output", "/tmp/native"], env=environment)
        wheels = list(output.glob("quant_kernel-*.whl"))
        if len(wheels) != 1:
            raise ValueError("build must produce exactly one native wheel")
        install(wheels[0])
        environment["PYTHONPATH"] = "/tmp/site:/opt/quant/backend:/opt/quant"
        execute([sys.executable, __file__, "regressions"], env=environment)
        execute([sys.executable, "-c", "import unittest; s=unittest.defaultTestLoader.discover('/source/backend/tests', pattern='test_engineering_candidate.py'); assert s.countTestCases()>0, 'candidate tests are required'; r=unittest.TextTestRunner(verbosity=2).run(s); assert r.wasSuccessful() and r.testsRun>len(r.skipped), 'candidate tests must execute and pass'"], env=environment)
        import quant_kernel
        catalog = [dict(item) for item in quant_kernel.catalog()]
        entry = next(item for item in catalog if item["strategy_type"] == request["strategy_type"])
        if request.get("required_capability") == "observe_market":
            import numpy as np
            empty = SimpleNamespace(integers=np.empty((0, 9), dtype=np.int64, order="F"),
                floats=np.empty((0, 35), dtype=np.float64, order="F"),
                sidecar={"symbols": [], "asset_types": [], "exchanges": []})
            checked = quant_kernel.observe_market(empty, {"strategy_type": request["strategy_type"], "params": entry["defaults"]})
            if not isinstance(checked.get("observations"), list):
                raise ValueError("Candidate observation capability must return observation facts")
        output.joinpath("manifest.json").write_text(json.dumps({"catalog_entry": entry,
            "kernel_version": quant_kernel.KERNEL_VERSION, "abi_version": quant_kernel.ABI_VERSION,
            "build_id": quant_kernel.BUILD_ID, "capabilities": [request.get("required_capability", "backtest")],
            "observation_contract": 1 if request.get("required_capability") == "observe_market" else None,
            "tests": ["native_backtest_kernel", "same_platform_unchanged_algorithm_ledgers", "engineering_candidate"]}, allow_nan=False))
        return
    wheel = Path("/artifact") / request["wheel"]
    if wheel.parent != Path("/artifact"):
        raise ValueError("invalid wheel path")
    install(wheel)
    import quant_kernel
    if operation == "normalize":
        result = dict(quant_kernel.normalize_strategy(request["strategy_type"], request["params"]))
        output.joinpath("normalized.json").write_text(json.dumps(result, allow_nan=False))
        return
    if operation == "observe":
        import numpy as np
        folder = Path("/dataset")
        integers = np.load(folder / "integers.npy", mmap_mode="r", allow_pickle=False)
        floats = np.load(folder / "floats.npy", mmap_mode="r", allow_pickle=False)
        sidecar = json.loads((folder / "sidecar.json").read_text())
        result = dict(quant_kernel.observe_market(SimpleNamespace(integers=integers, floats=floats, sidecar=sidecar), request["strategy"]))
        result["runtime_identity"] = {"build_id": quant_kernel.BUILD_ID, "abi_version": quant_kernel.ABI_VERSION,
            "kernel_version": quant_kernel.KERNEL_VERSION,
            "algorithm_revision": next(item["algorithm_revision"] for item in quant_kernel.catalog()
                if item["strategy_type"] == request["strategy"]["strategy_type"])}
        output.joinpath("observations.json").write_text(json.dumps(result, allow_nan=False, default=str))
        return
    if operation != "backtest":
        raise ValueError("unknown container operation")
    import numpy as np
    config = dict(request["config"])
    for field in ("start_date", "end_date"):
        config[field] = date.fromisoformat(config[field])
    session = quant_kernel.create_backtest_session(request["strategy"], config, lambda *_: False, lambda *_: False)
    for chunk in request["chunks"]:
        folder = Path("/dataset") / str(chunk)
        if not folder.resolve().is_relative_to(Path("/dataset")):
            raise ValueError("invalid dataset chunk")
        integers = np.load(folder / "integers.npy", mmap_mode="r", allow_pickle=False)
        floats = np.load(folder / "floats.npy", mmap_mode="r", allow_pickle=False)
        sidecar = json.loads((folder / "sidecar.json").read_text())
        session.consume(SimpleNamespace(integers=integers, floats=floats, sidecar=sidecar))
    result = session.finish()
    arrays = {}
    for group in ("signals", "trades", "equity", "universe_membership"):
        for field, values in dict(getattr(result, group) or {}).items():
            array = np.asarray(values)
            if array.dtype.kind == "O":
                array = np.asarray(values, dtype=str)
            arrays[group + "/" + field] = array
    arrays["metadata_json"] = np.asarray(json.dumps({"summary": dict(result.summary), "performance": dict(result.performance),
        "symbols": list(result.symbols), "runtime_identity": {"build_id": quant_kernel.BUILD_ID,
            "abi_version": quant_kernel.ABI_VERSION, "kernel_version": quant_kernel.KERNEL_VERSION,
            "algorithm_revision": next(item["algorithm_revision"] for item in quant_kernel.catalog()
                if item["strategy_type"] == request["strategy"]["strategy_type"])}}, allow_nan=False))
    np.savez_compressed(output / "result.npz", **arrays)


if __name__ == "__main__":
    main(sys.argv[1])
