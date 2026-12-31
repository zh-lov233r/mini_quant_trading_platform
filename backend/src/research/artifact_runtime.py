"""Trusted orchestration for credential-free native candidate containers."""
from __future__ import annotations
from datetime import UTC, datetime
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile
from types import SimpleNamespace
from uuid import uuid4
import numpy as np
from src.research.engineering_models import RuntimeArtifact
from src.research.service import ResearchError, get

REPOSITORY = Path(__file__).resolve().parents[3]


def storage_root():
    return Path(os.environ.get("QUANT_ENGINEERING_ROOT", str(Path.home() / "Library/Application Support/Quant/engineering"))).resolve()


def digest(path):
    with open_regular(path) as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def open_regular(path, *, max_size=None):
    """Open untrusted output without following links or blocking on special files."""
    try:
        if os.name == "nt":
            import msvcrt, win32file, pywintypes
            # Open the reparse point itself. Keep the verified handle through the read.
            try:
                handle = win32file.CreateFile(str(path), win32file.GENERIC_READ,
                    win32file.FILE_SHARE_READ, None, win32file.OPEN_EXISTING,
                    win32file.FILE_FLAG_OPEN_REPARSE_POINT, None)
            except pywintypes.error as exc:
                raise OSError("Research input is not accessible") from exc
            try:
                if (win32file.GetFileType(handle) != win32file.FILE_TYPE_DISK or
                        win32file.GetFileInformationByHandle(handle)[0] &
                        (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_DIRECTORY)):
                    raise OSError("Research input must be a regular disk file")
                descriptor = msvcrt.open_osfhandle(int(handle), os.O_RDONLY | os.O_BINARY)
                handle.Detach()
            finally:
                if handle:
                    handle.Close()
        else:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise ResearchError("invalid_runtime_output", "Runtime output must be an accessible regular file") from exc
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or (max_size is not None and info.st_size > max_size):
        os.close(descriptor)
        raise ResearchError("invalid_runtime_output", "Runtime output must be a bounded regular file")
    return os.fdopen(descriptor, "rb")


def read_json_output(path, *, max_size=128 * 1024):
    with open_regular(path, max_size=max_size) as stream:
        return json.load(stream)


def docker_environment():
    # Docker transport selection is inherited, never application/database credentials.
    keys = ("SYSTEMROOT", "WINDIR", "TMP", "TEMP", "PATH", "HOME", "USER", "TMPDIR", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG")
    return {key: os.environ[key] for key in keys if key in os.environ}


def runner_image():
    image = os.environ.get("QUANT_ENGINEERING_IMAGE", "quant-engineering-runner:1")
    try:
        result = subprocess.run(["docker", "image", "inspect", image, "--format", "{{.Id}}"],
            capture_output=True, text=True, check=True, timeout=15, env=docker_environment())
    except (OSError, subprocess.SubprocessError) as exc:
        raise ResearchError("engineering_runner_unavailable", "Build the configured engineering runner image before approval", 503) from exc
    identity = result.stdout.strip()
    if not identity.startswith("sha256:"):
        raise ResearchError("engineering_runner_unavailable", "Runner image is not content-addressed", 503)
    return identity


def stop_container(name):
    subprocess.run(["docker", "rm", "--force", name], capture_output=True, timeout=20, env=docker_environment())


def check_outputs(directory):
    def inaccessible(_error):
        raise ResearchError("invalid_runtime_output", "Container output must remain inspectable")
    total = 0; count = 0
    for folder, directories, files in os.walk(directory, followlinks=False, onerror=inaccessible):
        for name in directories + files:
            path = Path(folder, name); info = path.lstat(); count += 1
            if (os.name == "nt" and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT) or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)) or count > 200 or len(path.relative_to(directory).parts) > 4:
                raise ResearchError("invalid_runtime_output", "Container output must be bounded regular artifacts")
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
        if total > 512 * 1024 * 1024:
            raise ResearchError("engineering_output_limit", "Container artifact storage limit exceeded")


def run_container(*, image, operation, mounts, output, request, timeout=600, cancel_check=None, name=None):
    if not str(image).startswith("sha256:"):
        raise ValueError("container execution requires an immutable approved image")
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    identity = name or "quant-engineering-" + uuid4().hex
    with tempfile.TemporaryDirectory(prefix="quant-engineering-input-") as temporary:
        Path(temporary, "request.json").write_text(json.dumps(request, allow_nan=False), encoding="utf-8")
        command = ["docker", "run", "--rm", "--pull=never", "--name", identity,
            "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--pids-limit=128", "--memory=4g", "--cpus=2", "--user", "65534:65534" if os.name == "nt" else f"{os.getuid()}:{os.getgid()}",
            "--tmpfs", "/tmp:rw,nosuid,nodev,exec,size=2g", "--env", "HOME=/tmp",
            "--env", "PAPER_TRADING_SCHEDULER_ENABLED=false", "--env", "PAPER_TRADING_SCHEDULER_SUBMIT_ORDERS=false"]
        for host, target in [(Path(temporary), "/request"), *mounts]:
            host = Path(host).resolve(strict=True)
            command += ["--mount", f"type=bind,source={host},target={target},readonly"]
        command += ["--mount", f"type=bind,source={output},target=/output", image]
        if operation == "native-replay":
            command += ["python", "-I", "-B", "/replay.py"]
        else:
            command += ["python", "/opt/quant/backend/src/research/engineering_container.py", operation]
        log_path = output / "execution.log"
        descriptor = os.open(log_path, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(descriptor, "w+b") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, env=docker_environment())
            deadline = time.monotonic() + timeout
            try:
                while process.poll() is None:
                    check_outputs(output)
                    if cancel_check and cancel_check():
                        raise ResearchError("engineering_cancelled", "The owning research operation was cancelled")
                    if time.monotonic() > deadline:
                        raise ResearchError("engineering_timeout", "The approved container time budget was exhausted")
                    if os.fstat(log.fileno()).st_size > 8 * 1024 * 1024:
                        raise ResearchError("engineering_output_limit", "Container log limit exceeded")
                    time.sleep(0.2)
                check_outputs(output)
                if os.fstat(log.fileno()).st_size > 8 * 1024 * 1024:
                    raise ResearchError("engineering_output_limit", "Container log limit exceeded")
                if process.returncode:
                    log.seek(max(0, os.fstat(log.fileno()).st_size - 12000))
                    tail = log.read(12000).decode("utf-8", errors="replace")
                    raise ResearchError("engineering_validation_failed", tail, 422)
            finally:
                if process.poll() is None:
                    stop_container(identity)
                    process.wait(timeout=20)
    return output


def require_artifact(db, artifact_id, topic_id=None):
    artifact = get(db, RuntimeArtifact, str(artifact_id))
    expiry = artifact.expires_at
    if expiry and expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    if topic_id is not None and artifact.topic_id != str(topic_id):
        raise ResearchError("wrong_artifact_topic", "Runtime belongs to another research topic", 403)
    if artifact.status != "ready" or (expiry is not None and expiry <= datetime.now(UTC)):
        raise ResearchError("runtime_unavailable", "This temporary runtime expired; rebuild before further experiments")
    wheel = Path(artifact.storage_path)
    if wheel.is_symlink() or not wheel.is_file() or not wheel.resolve().is_relative_to(storage_root()):
        raise ResearchError("runtime_unavailable", "Runtime artifact is not available in managed storage")
    if digest(wheel) != artifact.artifact_sha256:
        raise ResearchError("runtime_integrity_failed", "Runtime artifact no longer matches its frozen hash")
    return artifact


def artifact_catalog(db, artifact_id, topic_id=None):
    return dict(require_artifact(db, artifact_id, topic_id).manifest["catalog_entry"])


def normalize_candidate(db, artifact_id, params):
    artifact = require_artifact(db, artifact_id)
    with tempfile.TemporaryDirectory(prefix="quant-normalize-") as output:
        run_container(image=artifact.manifest["runner_image"], operation="normalize",
            mounts=[(Path(artifact.storage_path).parent, "/artifact")], output=output,
            request={"wheel": Path(artifact.storage_path).name, "strategy_type": artifact.strategy_type, "params": params}, timeout=60)
        return read_json_output(Path(output, "normalized.json"))


def run_observe(artifact, prefix_directory, runtime, *, timeout=120, cancel_check=None, name=None):
    """Only a physically truncated prefix is mounted, never the label snapshot."""
    if "observe_market" not in artifact.manifest.get("capabilities", []) or artifact.manifest.get("observation_contract") != 1:
        raise ResearchError("runtime_observation_unavailable", "Artifact has no approved observation contract")
    with tempfile.TemporaryDirectory(prefix="quant-observe-output-") as output:
        run_container(image=artifact.manifest["runner_image"], operation="observe",
            mounts=[(Path(artifact.storage_path).parent, "/artifact"), (prefix_directory, "/dataset")],
            output=output, request={"wheel": Path(artifact.storage_path).name, "strategy": runtime},
            timeout=timeout, cancel_check=cancel_check, name=name)
        result = read_json_output(Path(output, "observations.json"), max_size=8 * 1024 * 1024)
        expected = {key: artifact.manifest[key] for key in ("build_id", "abi_version", "kernel_version")}
        expected["algorithm_revision"] = artifact.algorithm_revision
        if result.pop("runtime_identity") != expected:
            raise ResearchError("runtime_identity_mismatch", "Observation runtime differs from its frozen identity")
        return result


def validate_result_archive(archive):
    entries = archive.infolist()
    if len(entries) > 200 or len({item.filename for item in entries}) != len(entries) or sum(item.file_size for item in entries) > 1024 * 1024 * 1024:
        raise ResearchError("invalid_runtime_result", "Runtime array archive exceeds the allowed result boundary")
    for item in entries:
        with archive.open(item) as stream:
            version = np.lib.format.read_magic(stream)
            readers = {(1, 0): np.lib.format.read_array_header_1_0, (2, 0): np.lib.format.read_array_header_2_0}
            if version not in readers:
                raise ResearchError("invalid_runtime_result", "Unsupported runtime array format")
            shape, _, dtype = readers[version](stream)
            # Validate dimensions against actual bytes before NumPy allocates from an
            # untrusted header; a tiny ZIP member must not request a huge host array.
            dimensions = 0 if item.filename == "metadata_json.npy" else 1
            if (len(shape) != dimensions or dtype.hasobject or dtype.kind not in "biufUS"
                    or any(size < 0 for size in shape)
                    or math.prod(shape) * dtype.itemsize != item.file_size - stream.tell()):
                raise ResearchError("invalid_runtime_result", "Runtime array shape does not match its bounded payload")


def run_backtest(artifact, dataset_manifest, runtime_strategy, config, *, cancel_check=None, name=None):
    """Execute exported .npy chunks; never pass a DB connection or host credentials."""
    if "capabilities" in artifact.manifest and "backtest" not in artifact.manifest["capabilities"]:
        raise ResearchError("runtime_backtest_unavailable", "A signal-only artifact has no approved trading capability")
    with tempfile.TemporaryDirectory(prefix="quant-candidate-result-") as output:
        request = {"wheel": Path(artifact.storage_path).name, "strategy": runtime_strategy,
            "config": config, "chunks": dataset_manifest["chunks"]}
        run_container(image=artifact.manifest["runner_image"], operation="backtest",
            mounts=[(Path(artifact.storage_path).parent, "/artifact"), (dataset_manifest["directory"], "/dataset")],
            output=output, request=request, timeout=dataset_manifest.get("timeout", 3600),
            cancel_check=cancel_check, name=name)
        result = Path(output, "result.npz")
        with open_regular(result, max_size=256 * 1024 * 1024) as stream:
            with zipfile.ZipFile(stream) as archive:
                validate_result_archive(archive)
            stream.seek(0)
            with np.load(stream, allow_pickle=False) as arrays:
                metadata = json.loads(str(arrays["metadata_json"].item()))
                groups = {group: {key.split("/", 1)[1]: arrays[key].copy() for key in arrays.files if key.startswith(group + "/")}
                    for group in ("signals", "trades", "equity", "universe_membership")}
        expected_identity = {key: artifact.manifest[key] for key in ("build_id", "abi_version", "kernel_version")}
        expected_identity["algorithm_revision"] = artifact.algorithm_revision
        if metadata.pop("runtime_identity") != expected_identity:
            raise ResearchError("runtime_identity_mismatch", "Executed kernel does not match the approved artifact identity")
        if dataset_manifest.get("evidence_path"):
            evidence_path = Path(dataset_manifest["evidence_path"])
            evidence_path.parent.mkdir(parents=True, exist_ok=True)
            with open_regular(result) as source, evidence_path.open("wb") as destination:
                shutil.copyfileobj(source, destination)
        return SimpleNamespace(**metadata, **groups)
