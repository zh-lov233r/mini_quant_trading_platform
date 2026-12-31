"""Content-addressed inputs and independent, credential-free native replay.

The worker at the bottom runs under python -I. Keep the import surface free of
application startup, database and configuration code. No archived Python or
native code is executed on the host.
"""
from __future__ import annotations

from datetime import date, datetime, UTC
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from uuid import uuid4
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

import numpy as np
import quant_kernel


def archive_root() -> Path:
    from src.services.prepared_dataset_service import default_cache_root
    return default_cache_root() / "native-replays"


def _json(value):
    def encode(item):
        if isinstance(item, date):
            return item.isoformat()
        raise TypeError(f"Cannot freeze {type(item).__name__} in native replay")
    return json.dumps(value, allow_nan=False, separators=(",", ":"), default=encode).encode()


def _path(root, digest):
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("invalid_replay_digest")
    return root / digest


def _verified(root, digest):
    path = _path(root, digest)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"replay_blob_missing: {digest}")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"replay_blob_corrupt: {digest}")
    return path


def _put(root, data):
    digest = hashlib.sha256(data).hexdigest()
    path = root / digest
    if path.exists():
        if path.is_symlink() or path.stat().st_size != len(data):
            raise ValueError(f"replay_blob_corrupt: {digest}")
        return digest
    # Never publish a partial array to concurrent runs, even on cancellation.
    temp = root / (uuid4().hex + ".tmp")
    try:
        with temp.open("xb") as stream:
            stream.write(data)
        try:
            os.link(temp, path)
        except FileExistsError:
            _verified(root, digest)
    finally:
        temp.unlink(missing_ok=True)
    return digest


def _environment():
    return dict(python=platform.python_version(), platform=sys.platform,
                machine=platform.machine(), numpy=np.__version__, abi=quant_kernel.ABI_VERSION,
                build=quant_kernel.BUILD_ID, kernel=quant_kernel.KERNEL_VERSION,
                binary=quant_kernel.BINARY_SHA256)


def _write_ledger(path, result):
    # Stream one column at a time. Preserve native dtypes and NaN sentinels;
    # JSON avoids padding each variable-width string to the longest in its column.
    with ZipFile(path, "x") as ledger:
        def write(name, values):
            if not isinstance(values, np.ndarray):
                name += ".json"
                values = np.frombuffer(_json(values), dtype=np.uint8)
            entry = ZipInfo(name + ".npy")
            entry.compress_type = ZIP_DEFLATED
            with ledger.open(entry, "w", force_zip64=True) as stream:
                np.lib.format.write_array(stream, values, allow_pickle=False)

        write("symbols", result.symbols)
        for section in ("signals", "trades", "equity", "positions", "universe_membership"):
            for field, values in (getattr(result, section) or {}).items():
                write(f"{section}.{field}", values)
        for key, value in result.summary.items():
            write("summary." + key, np.asarray([value]))


def _archive_ledger(root, result):
    with tempfile.TemporaryDirectory(dir=root) as temp:
        path = Path(temp) / "result.npz"
        _write_ledger(path, result)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        try:
            os.link(path, root / digest)
        except FileExistsError:
            _verified(root, digest)
        return digest


def _difference(expected, actual):
    with np.load(expected, allow_pickle=False) as left, np.load(actual, allow_pickle=False) as right:
        if left.files != right.files:
            return "ledger_columns"
        for name in left.files:
            a, b = left[name], right[name]
            if name.endswith(".json"):
                if np.array_equal(a, b):
                    continue
                a, b = json.loads(a.tobytes()), json.loads(b.tobytes())
                row = next((i for i, pair in enumerate(zip(a, b)) if pair[0] != pair[1]), min(len(a), len(b)))
                return f"{name[:-5]}[{row}]"
            if a.dtype != b.dtype or a.shape != b.shape:
                return name + ".layout"
            equal = (a == b)
            if a.dtype.kind == "f":
                equal |= np.isnan(a) & np.isnan(b)
            if not equal.all():
                return f"{name}[{int(equal.argmin())}]"
    return None


class NativeArchive:
    def __init__(self):
        self.root = archive_root()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.chunks = []

    def consume(self, dataset):
        # Frozen geometry is a callable acceleration cache. The original warmup
        # rows let the independent kernel recompute the geometry from scratch.
        sidecar = {k: v for k, v in dataset.sidecar.items() if k != "frozen_sr_geometry"}
        chunk = {"sidecar": _put(self.root, _json(sidecar))}
        for name in ("integers", "floats"):
            matrix = getattr(dataset, name)
            data = memoryview(np.asfortranarray(matrix).T).cast("B")
            chunk[name] = {"shape": list(matrix.shape), "digest": _put(self.root, data)}
        self.chunks.append(chunk)

    def finish(self, run_id, runtime, options, revision, market, benchmark, result):
        env = _environment()
        binary = _path(self.root, env["binary"])
        if not binary.exists():
            if _put(self.root, Path(quant_kernel._native.__file__).read_bytes()) != env["binary"]:
                raise ValueError("loaded_kernel_changed_on_disk")
        env["image"] = os.environ.get("QUANT_REPLAY_IMAGE")
        if env["image"] and not re.fullmatch("sha256:[0-9a-f]{64}", env["image"]):
            raise ValueError("QUANT_REPLAY_IMAGE requires an immutable image ID")
        manifest = dict(schema=1, run_id=str(run_id), runtime=runtime, options=options,
                        revision=revision, environment=env, chunks=self.chunks,
                        market=_put(self.root, _json(market)), benchmark=_put(self.root, _json(benchmark)),
                        expected=_archive_ledger(self.root, result))
        self.input_digest = _input_digest(manifest)
        return _put(self.root, _json(manifest))


def _input_digest(data):
    # Two runs with different rules may use the same data. The manifest itself
    # includes the original run ID and is intentionally unique.
    return hashlib.sha256(_json([data["chunks"], data["market"], data["benchmark"]])).hexdigest()


def _manifest(root, digest):
    data = json.loads(_verified(root, digest).read_bytes())
    if data.get("schema") != 1 or not data.get("chunks"):
        raise ValueError("unsupported_replay_manifest")
    return data


def archive_files(manifest: str) -> set[Path]:
    root = archive_root()
    data = _manifest(root, manifest)
    keys = {manifest, data["expected"], data["environment"]["binary"], data["market"], data["benchmark"]}
    for part in data["chunks"]:
        keys.update((part["sidecar"], part["integers"]["digest"], part["floats"]["digest"]))
    return {_path(root, key) for key in keys}


def verify_archive(manifest: str) -> None:
    """Check every referenced input, executable and result before admission."""
    try:
        for path in archive_files(manifest):
            _verified(path.parent, path.name)
    except (OSError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("replay_material_unavailable") from exc


def bind_reused_inputs(source, target, runtime):
    root = archive_root()
    digest = source.summary_metrics["replay_manifest"]
    data = _manifest(root, digest)
    if data["run_id"] != str(source.id):
        raise ValueError("replay_run_mismatch")
    data.update(run_id=str(target.id), reused_from=str(source.id), runtime=runtime)
    target.summary_metrics = {**target.summary_metrics, "replay_manifest": _put(root, _json(data))}


def _run_isolated(inputs, digest, data, output):
    env = data["environment"]
    if env["image"]:
        from src.research.artifact_runtime import run_container
        from src.research.service import ResearchError
        if env["image"] != os.environ.get("QUANT_REPLAY_IMAGE"):
            raise ValueError("replay_image_not_approved")
        try:
            run_container(image=env["image"], operation="native-replay", output=output,
                          request={"digest": digest}, mounts=[(inputs, "/archive"), (__file__, "/replay.py")])
        except ResearchError as exc:
            raise ValueError("replay_container_failed") from exc
        return

    # Never use a path from the manifest. Only an installed, operator-trusted
    # interpreter with the recorded native module can run a historical build.
    python = sys.executable
    if any(env[k] != value for k, value in _environment().items()):
        digest_key = "QUANT_REPLAY_PYTHON_" + env["binary"].upper()
        python = os.environ.get(digest_key) or os.environ.get("QUANT_REPLAY_PYTHON")
        if not python or not Path(python).is_absolute():
            raise ValueError("replay_original_environment_required")
    # On Windows platform.machine() falls back to these two values if WMI times out.
    system_keys = ("SYSTEMROOT", "WINDIR", "PROCESSOR_ARCHITECTURE", "PROCESSOR_ARCHITEW6432")
    clean = {key: os.environ[key] for key in system_keys if key in os.environ}
    clean.update(TEMP=str(output), TMP=str(output), TMPDIR=str(output))
    process = subprocess.run([python, "-I", "-B", str(Path(__file__).resolve()), str(inputs), digest, str(output)],
                             env=clean, cwd=output, stdin=subprocess.DEVNULL, capture_output=True,
                             timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if process.returncode:
        raise ValueError("replay_original_environment_required" if process.returncode == 3 else "replay_execution_failed")


def guard_replay_windows(db, run):
    """Include all supporting windows, not only the visible trading interval."""
    from src.research.artifact_dataset import guard_frozen_windows
    root = archive_root()
    manifest = _manifest(root, run.summary_metrics.get("replay_manifest"))
    if manifest["run_id"] != str(run.id):
        raise ValueError("replay_run_mismatch")
    market = json.loads(_verified(root, manifest["market"]).read_bytes())
    guard_frozen_windows(db, market)


def _benchmark_difference(path, benchmark, cash, metrics):
    from src.services.backtest_benchmark_service import benchmark_metrics
    with np.load(path, allow_pickle=False) as actual:
        result = SimpleNamespace(
            equity={name: actual["equity." + name] for name in ("timestamp_us", "equity")},
            summary={"total_return": actual["summary.total_return"][0]})
        summary, _ = benchmark_metrics(benchmark, result, cash)
    for field, value in summary.items():
        if field == "metric_unavailable_reasons":
            if any(metrics[field].get(key) != reason for key, reason in value.items()):
                return "benchmark." + field
        elif value != metrics.get(field):
            return "benchmark." + field
    return None


def replay_run(run) -> dict:
    """The caller must authorize this exact, visible, unsealed source run."""
    root = archive_root()
    metrics = run.summary_metrics or {}
    digest = metrics.get("replay_manifest")
    if run.mode != "backtest" or run.status != "completed" or not digest:
        raise ValueError("replay_archive_unavailable")
    try:
        data = _manifest(root, digest)
        runtime, options = data["runtime"], data["options"]
        if (data["run_id"] != str(run.id) or str(run.strategy_id) != runtime["strategy_id"]
                or run.strategy_version != runtime["version"]
                or any(run.config_snapshot.get(key) != val for key, val in runtime["params"].items())
                or run.window_start.isoformat() != options["start_date"]
                or run.window_end.isoformat() != options["end_date"]
                or Decimal(str(options["initial_cash"])).quantize(Decimal("0.00000001")) != run.initial_cash
                or any(metrics["cost_model"][k] != options[k] for k in ("commission_bps", "commission_min", "slippage_bps"))
                or metrics["replay_input_sha256"] != _input_digest(data)
                or data["revision"] != metrics["kernel"]["strategy_revision"]
                or data["environment"]["binary"] != metrics["kernel"]["binary_sha256"]):
            raise ValueError("replay_run_mismatch")
        _verified(root, data["market"])
        benchmark = json.loads(_verified(root, data["benchmark"]).read_bytes())
        if (benchmark or {}).get("symbol") != ((run.benchmark_symbol or "").upper() or None):
            raise ValueError("replay_benchmark_mismatch")
        _verified(root, data["environment"]["binary"])
        expected = _verified(root, data["expected"])
        reports = root / "reports"
        reports.mkdir(mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=reports) as temp, tempfile.TemporaryDirectory(dir=root) as inputs:
            output = Path(temp)
            # Both execution modes receive only this run's inputs. The expected
            # ledger and executable bytes stay outside the worker's input set.
            for path in archive_files(digest) - {expected, root / data["environment"]["binary"]}:
                if path.is_symlink():
                    raise ValueError("invalid_replay_input")
                os.link(path, Path(inputs) / path.name)
            _run_isolated(Path(inputs), digest, data, output)
            actual = output / "result.npz"
            difference = _difference(expected, actual)
            if difference is None and benchmark:
                difference = _benchmark_difference(actual, benchmark, options["initial_cash"], metrics)
            replay_id = str(uuid4())
            report = dict(replay_id=replay_id, source_run_id=str(run.id), matched=difference is None,
                          first_difference=difference, algorithm_revision=data["revision"],
                          binary_sha256=data["environment"]["binary"])
            actual.replace(reports / (replay_id + ".npz"))
            (reports / (replay_id + ".json")).write_bytes(_json({
                **report, "manifest": digest, "finished_at": datetime.now(UTC)}))
            return report
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, AttributeError, BadZipFile) as exc:
        raise ValueError("replay_material_unavailable") from exc


def _worker(root, digest, output):
    data = _manifest(root, digest)
    env = data["environment"]
    if not all(env[key] == value for key, value in _environment().items()):
        raise SystemExit(3)
    options = data["options"]
    for name in ("start_date", "end_date"):
        options[name] = date.fromisoformat(options[name])
    session = quant_kernel.create_backtest_session(data["runtime"], options)
    for part in data["chunks"]:
        dataset = SimpleNamespace(sidecar=json.loads(_verified(root, part["sidecar"]).read_bytes()))
        for name, dtype in (("integers", "<i8"), ("floats", "<f8")):
            matrix = part[name]
            path = _verified(root, matrix["digest"])
            setattr(dataset, name, np.memmap(path, dtype=dtype, mode="r", shape=tuple(matrix["shape"]), order="F"))
        session.consume(dataset)
    _write_ledger(output / "result.npz", session.finish())


if __name__ == "__main__":
    def offline(event, args):
        if event.startswith(("socket.", "subprocess.")):
            raise PermissionError("Replay worker is offline")
    sys.addaudithook(offline)
    if len(sys.argv) == 1:
        _worker(Path("/archive"), json.loads(Path("/request/request.json").read_bytes())["digest"], Path("/output"))
    else:
        _worker(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
