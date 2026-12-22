"""Immutable, process-shared geometry derived only from verified frozen research inputs."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import logging
import os
import re
from pathlib import Path
import sqlite3
from time import perf_counter, sleep
import zlib

import quant_kernel
from sqlalchemy.exc import SQLAlchemyError

from src.services.prepared_dataset_service import prepared_dataset_key
from src.services.support_resistance_service import normalized_detector_params


def geometry_key(pipeline, runtime, revision):
    return prepared_dataset_key({
        "format": 1,
        "manifest": pipeline.metadata["key"],
        "content": pipeline.metadata["content_sha256"],
        "warmup_start": pipeline.start.isoformat(),
        "trial_start": pipeline.trial_start.isoformat(),
        "trial_end": pipeline.end.isoformat(),
        "detector": normalized_detector_params(runtime["params"]),
        "revision": revision,
        "kernel": [quant_kernel.ABI_VERSION, quant_kernel.BUILD_ID, quant_kernel.BINARY_SHA256],
    })


def cache_enabled():
    return os.getenv("BACKTEST_FROZEN_SR_GEOMETRY_CACHE_ENABLED", "true").lower() in {"true", "1", "yes"}


def cache_metrics():
    return {"status": "bypassed", "wait_ms": 0.0, "build_ms": 0.0, "read_ms": 0.0, "bytes": 0}


def _native_integer(token):
    # Native JSON emits IEEE-754 negative zero as "-0", which Python otherwise reads as int(0).
    return -0.0 if token == "-0" else int(token)


def _checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


if os.name == "nt":
    import stat

    import pywintypes
    import win32con
    import win32file
    import winerror

    def _is_link(path):
        # Windows directory junctions and other reparse points can redirect cache access.
        try:
            return bool(path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        except FileNotFoundError:
            return False

    def _lock(root, key):
        # Open the reparse point itself. Deny replacement for the life of this handle.
        handle = win32file.CreateFile(
            str(root / (key + ".lock")), win32file.GENERIC_READ | win32file.GENERIC_WRITE,
            win32file.FILE_SHARE_READ | win32file.FILE_SHARE_WRITE, None, win32file.OPEN_ALWAYS,
            win32file.FILE_FLAG_OPEN_REPARSE_POINT, None,
        )
        try:
            info = win32file.GetFileInformationByHandle(handle)
            if (win32file.GetFileType(handle) != win32file.FILE_TYPE_DISK or info[7] != 1
                    or info[0] & (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_DIRECTORY)):
                raise OSError("frozen SR cache lock must be a regular disk file with a single link")
            return handle
        except BaseException:
            handle.close()
            raise

    def _try_lock(lock, *, exclusive):
        flags = win32con.LOCKFILE_FAIL_IMMEDIATELY
        if exclusive:
            flags |= win32con.LOCKFILE_EXCLUSIVE_LOCK
        try:
            # Every process locks the same byte, even on a newly created empty file.
            win32file.LockFileEx(lock, flags, 1, 0, pywintypes.OVERLAPPED())
        except pywintypes.error as exc:
            if exc.winerror == winerror.ERROR_LOCK_VIOLATION:
                return False
            raise
        return True

    def _unlock(lock):
        win32file.UnlockFileEx(lock, 1, 0, pywintypes.OVERLAPPED())
else:
    import fcntl

    def _is_link(path):
        return path.is_symlink()

    def _lock(root, key):
        return os.fdopen(os.open(root / (key + ".lock"), os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600), "rb+")

    def _try_lock(lock, *, exclusive):
        try:
            fcntl.flock(lock, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def _unlock(lock):
        fcntl.flock(lock, fcntl.LOCK_UN)


class FrozenGeometry:
    """Hold a shared read pin or the single writer pin until the run completes."""

    def __init__(self, root: Path, key: str, metrics: dict):
        self.root = root
        self.key = key
        self.metrics = metrics
        self.connection = None
        self.lock = None
        self.staged = root / (key + ".partial")
        self.target = None
        self.writer = False

    def acquire(self, check_cancel, verify_access=lambda: None):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if _is_link(self.root):
            raise ValueError("frozen SR cache root must be a local directory")
        self.lock = _lock(self.root, self.key)
        started = perf_counter()
        try:
            while True:
                check_cancel()
                if not _try_lock(self.lock, exclusive=False):
                    sleep(0.05)
                    continue
                candidates = sorted(self.root.glob(self.key + ".*.sqlite"))
                if candidates:
                    verify_access()
                    path = candidates[0]
                    read_started = perf_counter()
                    if (len(candidates) == 1 and not _is_link(path) and path.is_file()
                            and _checksum(path) == path.name.split(".")[1]):
                        self.connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
                        self.metrics.update(status="hit", bytes=path.stat().st_size,
                            read_ms=(perf_counter() - read_started) * 1000)
                        break
                _unlock(self.lock)
                if not _try_lock(self.lock, exclusive=True):
                    sleep(0.05)
                    continue
                # A builder may have published while we changed from shared to exclusive.
                if sorted(self.root.glob(self.key + ".*.sqlite")) != candidates:
                    _unlock(self.lock)
                    continue
                verify_access()
                for path in candidates:
                    path.unlink()
                self.staged.unlink(missing_ok=True)
                self.writer = True
                break
            self.metrics["wait_ms"] = round(max(0., (perf_counter() - started) * 1000 - self.metrics["read_ms"]), 3)
        except BaseException:
            self.close()
            raise

    def read(self, instrument):
        started = perf_counter()
        record = self.connection.execute("SELECT payload FROM timelines WHERE instrument_id = ?", (instrument,)).fetchone()
        if record is None:
            raise ValueError("instrument missing from frozen SR geometry")
        encoded = zlib.decompress(record[0])
        # Native timelines are compact JSON arrays/objects. Keep the standard fast decoder
        # for ordinary instruments; the hook applies to numeric tokens only, never strings.
        if b"-0," in encoded or b"-0}" in encoded or b"-0]" in encoded:
            zones, regimes = json.loads(encoded, parse_int=_native_integer)
        else:
            zones, regimes = json.loads(encoded)
        births = [zone for zone in zones if zone["status"] == "active"]
        self.metrics["read_ms"] += (perf_counter() - started) * 1000
        return {"frozen_zone_births": births, "regime_timeline": regimes}

    def stage(self, state, check_cancel):
        """Store native JSON directly, retaining only one instrument's timeline in Python."""
        started = perf_counter()
        with self.staged.open("xb"):
            pass
        os.chmod(self.staged, 0o600)
        db = sqlite3.connect(self.staged)
        try:
            db.execute("PRAGMA journal_mode=OFF")
            db.execute("CREATE TABLE timelines (instrument_id INTEGER PRIMARY KEY, payload BLOB NOT NULL)")
            for symbol in state.symbols.values():
                check_cancel()
                columns = []
                for versions in (symbol.zone_versions, symbol.regime_versions):
                    encoded = versions.encoded_rows() if versions else ()
                    columns.append("[" + ",".join(encoded) + "]")
                payload = zlib.compress(("[" + ",".join(columns) + "]").encode(), level=1)
                db.execute("INSERT INTO timelines VALUES (?,?)", (symbol.instrument_id, payload))
            db.commit()
        finally:
            db.close()
        self.target = self.root / (self.key + "." + _checksum(self.staged) + ".sqlite")
        self.metrics.update(status="built", bytes=self.staged.stat().st_size,
            build_ms=round((perf_counter() - started) * 1000, 3))

    def publish(self):
        if self.target is not None:
            os.replace(self.staged, self.target)

    def publish_after_commit(self, db, run):
        """A disk publication failure cannot undo a committed trading result."""
        if self.target is None:
            return
        try:
            self.publish()
        except OSError:
            log = logging.getLogger(__name__)
            log.exception("Could not publish frozen SR geometry for completed run %s", run.id)
            self.metrics.update(status="bypassed", bytes=0)
            try:
                summary = run.summary_metrics
                run.summary_metrics = {**summary, "performance": {
                    **summary["performance"], "sr_geometry_cache": dict(self.metrics)}}
                db.commit()
            except SQLAlchemyError:
                # The run and its trades are durable. Keep their completed status even if
                # this second transaction cannot correct the optional diagnostic.
                db.rollback()
                log.exception("Could not update frozen SR cache diagnostics for run %s", run.id)

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        if self.lock is not None:
            try:
                if self.writer:
                    self.staged.unlink(missing_ok=True)
            finally:
                self.lock.close()
                self.lock = None


def cleanup_frozen_geometry(root: Path, *, max_bytes: int, apply=False) -> dict:
    """Preview or evict the oldest generated timelines, skipping live readers/builders."""
    if max_bytes < 0:
        raise ValueError("max_bytes must be nonnegative")
    if _is_link(root):
        raise ValueError("frozen SR cache root must be a local directory")
    entries = []
    for path in root.glob("*"):
        partial = bool(re.fullmatch(r"[0-9a-f]{64}\.partial", path.name))
        if not partial and not re.fullmatch(r"[0-9a-f]{64}\.[0-9a-f]{64}\.sqlite", path.name):
            continue
        if _is_link(path):
            continue
        try:
            stat = path.stat()
        except FileNotFoundError:
            continue
        entries.append((not partial, stat.st_mtime_ns, path, stat.st_size))
    total = sum(size for _, _, _, size in entries)
    report = {"dry_run": not apply, "total_bytes": total, "candidate_bytes": 0,
              "removed_bytes": 0, "pinned_bytes": 0, "stale_partial_bytes": 0}
    for complete, _, path, size in sorted(entries):
        if complete and total <= max_bytes:
            break
        with closing(_lock(root, path.name.split(".")[0])) as lock:
            if not _try_lock(lock, exclusive=True):
                report["pinned_bytes"] += size
                continue
            if path.exists():
                report["candidate_bytes"] += size
                if not complete:
                    report["stale_partial_bytes"] += size
                if apply:
                    path.unlink()
                    report["removed_bytes"] += size
            total -= size
    return report


if __name__ == "__main__":
    import argparse
    from src.research.artifact_runtime import storage_root
    parser = argparse.ArgumentParser(description="Preview or evict unpinned frozen SR geometry by size.")
    parser.add_argument("--max-bytes", type=int, required=True, help="Budget for complete timelines.")
    parser.add_argument("--apply", action="store_true", help="Remove the unpinned files listed by the size policy.")
    options = parser.parse_args()
    print(json.dumps(cleanup_frozen_geometry(storage_root() / "frozen-sr-geometry",
        max_bytes=options.max_bytes, apply=options.apply)))
