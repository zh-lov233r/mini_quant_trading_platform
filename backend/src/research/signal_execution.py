"""Frozen daily market observations and platform-owned forward labels.

The worker owns scheduling; this module has no trading, approval or queue side effects.
"""
from collections import Counter
from datetime import UTC, date, datetime, timedelta
import copy
import hashlib
import json
import math
from pathlib import Path
import shutil
import tempfile
import time
from types import SimpleNamespace
from uuid import uuid4
import numpy as np
from sqlalchemy import select
from src.models.tables import Instrument, Strategy, SignalMarketSession
from src.research.signal_schemas import SignalStudyPlan
from src.research import signal_statistics
from src.services.prepared_dataset_service import (
    PreparedDataset, PreparedDatasetCache, PREPARED_FLOAT_INDEX as F,
    PREPARED_INTEGER_INDEX as I, PREPARED_DATE_SENTINEL, build_prepared_dataset_manifest,
)


def _services():
    from src.research import service
    return service


def _calendar(db, market, start, end):
    rows = list(db.scalars(select(SignalMarketSession).where(SignalMarketSession.market == market,
        SignalMarketSession.session_date.between(start, end)).order_by(SignalMarketSession.session_date)))
    # Closed days are needed too: missing vendor calendar rows cannot masquerade as holidays.
    if len(rows) != (end - start).days + 1:
        raise _services().ResearchError("signal_calendar_incomplete", "Import the complete local market calendar before approval", 422)
    if any(row.is_open and (row.closes_at is None or row.opens_at is None) for row in rows):
        raise _services().ResearchError("signal_calendar_incomplete", "Open sessions require open and close timestamps", 422)
    return {row.session_date.isoformat(): row.closes_at.astimezone(UTC).isoformat() for row in rows if row.is_open}


def validate_signal_plan(db, topic_id, draft, *, frozen_universe=None, engineering=False):
    from src.services.research_experiment_service import _load_universe
    from src.services.backtest_universe_service import resolve_backtest_universe
    from src.services.strategy_registry import build_runtime_payload, build_strategy_catalog, required_feature_keys, normalize_strategy_params
    from src.research.artifact_runtime import require_artifact, normalize_candidate
    import quant_kernel
    service = _services()
    if isinstance(draft, dict):
        draft = SignalStudyPlan.model_validate(draft, context={"engineering": engineering})
    service.guard_window(db, draft.window.start_date, draft.window.end_date)
    if draft.window.end_date >= datetime.now(UTC).date():
        raise service.ResearchError("signal_window_not_closed", "Daily signal research requires completed historical dates", 422)
    end = draft.sealed_holdout.end_date if draft.sealed_holdout else draft.window.end_date
    if frozen_universe is None:
        adapter = SimpleNamespace(basket_id=draft.basket_id, universe_policy=draft.universe_policy,
            in_sample=draft.window, out_of_sample=draft.sealed_holdout or draft.window)
        _, universe = _load_universe(db, adapter)
        if not universe.get("instrumentIds"):
            resolved = resolve_backtest_universe(db, universe["symbols"], start_date=draft.window.start_date, end_date=end)
            universe = {**universe, "instrumentIds": resolved.instrument_ids, "instrumentIdentity": resolved.manifest()}
        benchmark = resolve_backtest_universe(db, [draft.benchmark_symbol], start_date=draft.window.start_date, end_date=end)
        if len(benchmark.instrument_ids) != 1:
            raise service.ResearchError("signal_benchmark_ambiguous", "Benchmark must identify one historical instrument", 422)
        members = list(db.scalars(select(Instrument).where(Instrument.id.in_(universe["instrumentIds"] + benchmark.instrument_ids))))
        currencies = {item.currency for item in members}
        if len(currencies) != 1 or not currencies.issubset({"USD", "CNY"}):
            raise service.ResearchError("signal_mixed_market", "Signal definitions and benchmark must share one supported daily market", 422)
        market = "CN" if currencies == {"CNY"} else "US"
        sessions = _calendar(db, market, draft.window.start_date, draft.window.end_date)
        holdout = _calendar(db, market, draft.sealed_holdout.start_date, draft.sealed_holdout.end_date) if draft.sealed_holdout else {}
        universe = {**universe, "market": market, "benchmark_id": benchmark.instrument_ids[0],
            "benchmark_symbol": draft.benchmark_symbol,
            "sessions": list(sessions), "holdout_sessions": list(holdout), "closes_at": {**sessions, **holdout}}
    else:
        universe = copy.deepcopy(frozen_universe)
    if not universe["instrumentIds"] or len(universe["instrumentIds"]) > 1000:
        raise service.ResearchError("signal_universe_limit", "A signal study requires 1 to 1000 approved instruments", 422)
    catalog = {item["strategy_type"]: item for item in build_strategy_catalog()}
    definitions = []
    for definition in draft.definitions:
        if definition.strategy_id:
            strategy = service.get(db, Strategy, definition.strategy_id)
            runtime = build_runtime_payload(strategy, params_override=definition.params or None)
            entry = catalog[strategy.strategy_type]
            identity = {"strategy_id": str(strategy.id), "strategy_key": str(strategy.strategy_key), "version": strategy.version,
                "algorithm_revision": strategy.algorithm_revision, "build_id": quant_kernel.BUILD_ID,
                "abi_version": quant_kernel.ABI_VERSION, "kernel_version": quant_kernel.KERNEL_VERSION}
            required = required_feature_keys(strategy.strategy_type, runtime["params"])
        elif definition.runtime_artifact_id:
            artifact = require_artifact(db, definition.runtime_artifact_id, topic_id)
            if "observe_market" not in artifact.manifest.get("capabilities", []):
                raise service.ResearchError("runtime_observation_unavailable", "Build an artifact with an approved observation capability", 422)
            entry = artifact.manifest["catalog_entry"]
            runtime = {"strategy_type": artifact.strategy_type, "params": normalize_candidate(db, artifact.id, definition.params or entry["defaults"])}
            identity = {"runtime_artifact_id": artifact.id, "artifact_sha256": artifact.artifact_sha256,
                "algorithm_revision": artifact.algorithm_revision,
                **{key: artifact.manifest[key] for key in ("build_id", "abi_version", "kernel_version")}}
            required = entry["required_features"]
        elif definition.strategy_type in catalog:
            entry = catalog[definition.strategy_type]
            runtime = {"strategy_type": definition.strategy_type,
                "params": normalize_strategy_params(definition.strategy_type, definition.params or entry["defaults"])}
            identity = {"strategy_id": None, "strategy_key": None, "version": None,
                "algorithm_revision": entry["algorithm_revision"], "build_id": quant_kernel.BUILD_ID,
                "abi_version": quant_kernel.ABI_VERSION, "kernel_version": quant_kernel.KERNEL_VERSION}
            required = required_feature_keys(definition.strategy_type, runtime["params"])
        else:
            if not engineering:
                raise service.ResearchError("signal_runtime_required", "Custom conditions require approved engineering", 422)
            runtime = {"strategy_type": definition.strategy_type, "params": definition.params}
            identity = {"pending_engineering": True}; required = []; entry = {"history_length": 252}
        definitions.append({"key": definition.key, "name": definition.name, "runtime": runtime,
            "identity": identity, "required_features": required, "history_length": entry["history_length"],
            "params_hash": service.canonical_hash(runtime["params"])})
    days = len(universe["sessions"]); reserved = len(universe["holdout_sessions"]) * len(definitions)
    calls = days * len(definitions)
    cells = (days + len(universe["holdout_sessions"])) * len(definitions) * len(draft.directions) * 5 * draft.statistics.replicates
    if calls + reserved > draft.budget.max_prefix_calls or cells > draft.budget.max_statistic_cells:
        raise service.ResearchError("signal_budget_exceeded", "Budget must cover all approved windows, prefixes and inference cells", 422)
    if not days:
        raise service.ResearchError("signal_empty_window", "The approved window has no trading sessions", 422)
    return {"spec": draft.model_dump(mode="json", by_alias=True), "universe": universe, "definitions": definitions,
        "initial_trial_count": calls, "discovery_budget": draft.budget.max_prefix_calls - reserved,
        "holdout_reserved": reserved, "verification_reserved": 0, "statistic_cells": cells}


def _merge(chunks):
    from src.services.columnar_market_data_loader import canonicalize_rows
    dictionaries = {"symbols": [], "asset_types": [], "exchanges": []}
    integers, floats, actions = [], [], []
    for dataset in chunks:
        values = dataset.integers.copy(order="F")
        for key, column in (("symbols", 4), ("asset_types", 5), ("exchanges", 6)):
            mapping = []
            for item in dataset.sidecar[key]:
                if item not in dictionaries[key]: dictionaries[key].append(item)
                mapping.append(dictionaries[key].index(item))
            values[:, column] = np.asarray(mapping)[values[:, column]]
        integers.append(values); floats.append(dataset.floats.copy(order="F"))
        actions.extend(dataset.sidecar.get("corporate_actions", []))
    if not integers:
        raise _services().ResearchError("signal_no_data", "No daily observations are available")
    dataset = PreparedDataset.opened(np.asfortranarray(np.concatenate(integers)), np.asfortranarray(np.concatenate(floats)), dictionaries)
    dataset.sidecar.update(canonicalize_rows(dataset), **dataset.mapping_sidecar())
    dataset.sidecar["corporate_actions"] = list({tuple(action): action for action in actions}.values())
    return dataset


def prepare(db, plan, step):
    """Freeze once per durable step. Caller persists the returned payload before dispatch."""
    from src.research.artifact_runtime import storage_root, digest, require_artifact, open_regular
    from src.services.columnar_market_data_loader import MarketDatasetPipeline, close_market_dataset
    from src.services.market_data_maintenance_service import acquire_market_data_read_lock
    from src.services.backtest_engine import _split_adjustments
    service = _services(); spec = SignalStudyPlan.model_validate(plan.spec)
    window = spec.sealed_holdout if step.step_type == "holdout" else spec.window
    if window is None: raise ValueError("holdout window is missing")
    if window.end_date >= datetime.now(UTC).date():
        raise service.ResearchError("signal_window_not_closed", "Signal execution requires completed historical dates")
    snapshot = plan.snapshot
    definitions = copy.deepcopy(snapshot["definitions"])
    # Warmup is intentionally explicit, bounded, and included in the seal check.
    coverage_start = window.start_date - timedelta(days=400)
    service.guard_window(db, coverage_start, window.end_date)
    root = storage_root() / "signal-studies" / str(step.id)
    if root.is_symlink() or root.resolve() != root:
        raise service.ResearchError("signal_snapshot_invalid", "Signal snapshot must not be a symbolic link")
    for definition in definitions:
        identity = definition["identity"]
        if identity.get("runtime_artifact_id"):
            artifact = require_artifact(db, identity["runtime_artifact_id"], plan.topic_id)
            definition["artifact"] = {"storage_path": artifact.storage_path, "artifact_sha256": artifact.artifact_sha256,
                "manifest": artifact.manifest, "algorithm_revision": artifact.algorithm_revision}
        risk = definition["runtime"]["params"].get("risk", {})
        if definition["runtime"]["strategy_type"] == "support_resistance" and risk.get("market_filter_enabled"):
            service.guard_window(db, coverage_start - timedelta(days=600), window.end_date)
    universe = snapshot["universe"]
    scope = {"step_id": str(step.id), "plan_id": str(plan.id), "topic_id": str(plan.topic_id),
        "spec": spec.model_dump(mode="json", by_alias=True), "definitions": definitions, "universe": universe,
        "window": window.model_dump(mode="json", by_alias=True), "phase": "confirmation" if step.step_type == "holdout" else "exploratory",
        "sessions": universe["holdout_sessions"] if step.step_type == "holdout" else universe["sessions"], "directory": str(root)}
    if root.exists():
        with open_regular(root / "payload.json", max_size=128 * 1024 * 1024) as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest(); stream.seek(0)
            saved_hash = (step.input_manifest or {}).get("payload_sha256")
            if saved_hash and checksum != saved_hash:
                raise service.ResearchError("signal_snapshot_invalid", "The frozen signal payload checksum changed")
            payload = json.load(stream)
        if any(payload.get(key) != value for key, value in scope.items()):
            raise service.ResearchError("signal_snapshot_invalid", "The frozen signal payload differs from its approved scope")
        return payload
    ids = sorted(set(universe["instrumentIds"] + [universe["benchmark_id"]]))
    acquire_market_data_read_lock(db, allow_draining=True)
    contexts = {}
    for definition in definitions:
        risk = definition["runtime"]["params"].get("risk", {})
        if definition["runtime"]["strategy_type"] == "support_resistance" and risk.get("market_filter_enabled"):
            symbol = risk["market_filter_symbol"]
            from src.services.support_resistance_risk_service import load_support_risk_context
            contexts[symbol] = load_support_risk_context(db, risk, coverage_start, window.end_date)
    actions = _split_adjustments(db, instrument_ids=ids, start_date=coverage_start, end_date=window.end_date)
    manifest = build_prepared_dataset_manifest(strategy_type="signal_frozen", universe=universe, instrument_ids=ids,
        coverage_date_range=(coverage_start, window.end_date), requested_date_range=(window.start_date, window.end_date),
        universe_policy=spec.universe_policy.model_dump(mode="json", by_alias=True) if spec.universe_policy else None)
    pipeline = MarketDatasetPipeline(db, PreparedDatasetCache(), manifest, {}, actions)
    chunks = []
    try:
        for chunk in pipeline:
            values = chunk.dataset
            chunks.append(PreparedDataset.opened(values.integers.copy(order="F"), values.floats.copy(order="F"), copy.deepcopy(values.sidecar)))
            close_market_dataset(values)
            if sum(len(item) for item in chunks) > 3000000:
                raise service.ResearchError("signal_dataset_limit", "The approved daily snapshot exceeds 3 million rows")
        dataset = _merge(chunks)
    finally:
        pipeline.close()
    root.parent.mkdir(parents=True, exist_ok=True)
    temporary = root.parent / ("." + str(step.id) + "-" + uuid4().hex); temporary.mkdir()
    try:
        np.save(temporary / "integers.npy", dataset.integers, allow_pickle=False)
        np.save(temporary / "floats.npy", dataset.floats, allow_pickle=False)
        (temporary / "sidecar.json").write_text(json.dumps(service.json_value(dataset.sidecar), allow_nan=False))
        (temporary / "contexts.json").write_text(json.dumps(service.json_value(contexts), allow_nan=False))
        hashes = {name: digest(temporary / name) for name in ("integers.npy", "floats.npy", "sidecar.json", "contexts.json")}
        payload = {**scope, "hashes": hashes, "dataset_sha256": service.canonical_hash(hashes)}
        (temporary / "payload.json").write_text(json.dumps(payload, allow_nan=False))
        temporary.rename(root)
        return payload
    finally:
        if temporary.exists(): shutil.rmtree(temporary)


def _row(dataset, index):
    ints, floats = dataset.integers[index], dataset.floats[index]
    value = {key: float(floats[column]) if math.isfinite(floats[column]) else None for key, column in F.items()}
    value.update(instrument_id=int(ints[I["instrument_id"]]), dt_ny=date.fromordinal(int(ints[I["dt_ordinal"]])),
        symbol=dataset.sidecar["symbols"][int(ints[I["symbol_id"]])],
        asset_type=dataset.sidecar["asset_types"][int(ints[I["asset_type_id"]])],
        exchange=dataset.sidecar["exchanges"][int(ints[I["exchange_id"]])])
    for field in ("listed", "delisted"):
        ordinal = int(ints[I[field + "_ordinal"]])
        value[field + "_at"] = None if ordinal == PREPARED_DATE_SENTINEL else date.fromordinal(ordinal)
    return value


def prefix_dataset(dataset, day, allowed_ids, context=None, *, current_only=False):
    """Physically remove future rows and future metadata before crossing the boundary."""
    from src.services.columnar_market_data_loader import canonicalize_rows
    days = dataset.integers[:, I["dt_ordinal"]]
    mask = days == day.toordinal() if current_only else days <= day.toordinal()
    mask &= days >= dataset.integers[:, I["listed_ordinal"]]
    indices = np.flatnonzero(mask)
    mask = indices[np.isin(dataset.integers[indices, I["instrument_id"]], allowed_ids)]
    integers = np.asfortranarray(dataset.integers[mask]); floats = np.asfortranarray(dataset.floats[mask])
    integers[integers[:, I["delisted_ordinal"]] > day.toordinal(), I["delisted_ordinal"]] = PREPARED_DATE_SENTINEL
    sidecar = {key: list(dataset.sidecar[key]) for key in ("symbols", "asset_types", "exchanges")}
    prefix = PreparedDataset.opened(integers, floats, sidecar)
    prefix.sidecar.update(canonicalize_rows(prefix), **prefix.mapping_sidecar())
    prefix.sidecar["corporate_actions"] = [row for row in dataset.sidecar.get("corporate_actions", [])
        if row[0] <= day.isoformat() and row[1] in allowed_ids]
    prefix.sidecar["market_context"] = {"market": {key: value for key, value in (context or {}).get("market", {}).items()
        if int(key) <= day.toordinal()}}
    return prefix


def labels_for_event(event, rows, benchmark, sessions, actions, horizons=(1, 5, 10, 20, 40)):
    """T-close / next valid open / fixed exchange-session close; no trade engine."""
    origin = event["origin_date"]; forward = [day for day in sessions if day > origin]
    if not forward:
        return {str(h): {"status": "right_censored", "excess": None} for h in horizons}
    entry_day = next((day for day in forward if day in rows and rows[day].get("open") and rows[day]["open"] > 0), None)
    if entry_day is None:
        return {str(h): {"status": "no_next_open", "excess": None} for h in horizons}
    entry_index = sessions.index(entry_day); entry = rows[entry_day]["open"]
    def value_at(series, identity, end, field):
        value = series.get(end, {}).get(field)
        if value is None or not math.isfinite(value) or value <= 0: return None
        factor = math.prod(float(factor) for day, item, factor in actions if item == identity and entry_day < day <= end)
        return value * factor
    output = {}; direction = 1 if event["direction"] == "bullish" else -1
    for horizon in horizons:
        if entry_index + horizon - 1 >= len(sessions):
            output[str(horizon)] = {"status": "right_censored", "excess": None}; continue
        end = sessions[entry_index + horizon - 1]
        end_price = value_at(rows, event["instrument_id"], end, "close")
        delisted = rows[event["origin_date"]].get("delisted_at")
        status = "ok"
        sensitivity = None
        if delisted and delisted.isoformat() <= end and end_price is None:
            last = max((day for day in rows if entry_day <= day <= end), default=entry_day)
            last_close = value_at(rows, event["instrument_id"], last, "close")
            sensitivity = last_close / entry - 1 if last_close is not None else None
            output[str(horizon)] = {"status": "delisted_exit_missing", "excess": None,
                "delisting_last_close_return": sensitivity}; continue
        if end_price is None:
            output[str(horizon)] = {"status": "missing_exit_price", "excess": None}; continue
        bench_entry = benchmark.get(entry_day, {}).get("open")
        bench_id = benchmark.get(entry_day, {}).get("instrument_id")
        bench_exit = value_at(benchmark, bench_id, end, "close")
        stock_return = end_price / entry - 1
        if bench_entry is None or not math.isfinite(bench_entry) or bench_entry <= 0 or bench_exit is None:
            output[str(horizon)] = {"status": "missing_benchmark", "return": stock_return, "excess": None}; continue
        bench_return = bench_exit / bench_entry - 1
        window = sessions[entry_index:entry_index + horizon]
        highs = [value_at(rows, event["instrument_id"], day, "high") for day in window]
        lows = [value_at(rows, event["instrument_id"], day, "low") for day in window]
        complete_path = all(high is not None and low is not None and high >= low for high, low in zip(highs, lows))
        output[str(horizon)] = {"status": status, "entry_date": entry_day, "exit_date": end,
            "return": stock_return, "benchmark_return": bench_return, "excess": direction * (stock_return - bench_return),
            "mfe": max(v / entry - 1 for v in highs) if complete_path else None,
            "mae": min(v / entry - 1 for v in lows) if complete_path else None,
            "path_status": "complete" if complete_path else "missing_path_price",
            "delisting_last_close_return": sensitivity}
    return output


def execute(payload, cancel_check=lambda: False, progress=None):
    from src.research.artifact_runtime import storage_root, digest, open_regular, run_observe
    from src.services.backtest_universe_service import point_in_time_entry_eligible
    import quant_kernel
    service = _services(); spec = SignalStudyPlan.model_validate(payload["spec"])
    deadline = datetime.fromisoformat(payload["deadline"]) if payload.get("deadline") else None
    if deadline and datetime.now(UTC) >= deadline:
        raise service.ResearchError("signal_time_budget", "The approved signal computation deadline has elapsed")
    root = Path(payload["directory"])
    if root.is_symlink() or not root.resolve().is_relative_to(storage_root()):
        raise service.ResearchError("signal_snapshot_invalid", "Signal snapshot is outside managed storage")
    if service.canonical_hash(payload["hashes"]) != payload["dataset_sha256"]:
        raise service.ResearchError("signal_snapshot_invalid", "Signal snapshot fingerprint does not match its files")
    for name, expected in payload["hashes"].items():
        if name not in {"integers.npy", "floats.npy", "sidecar.json", "contexts.json"} or digest(root / name) != expected:
            raise service.ResearchError("signal_snapshot_invalid", "Signal snapshot identity changed")
    with open_regular(root / "sidecar.json") as stream: sidecar = json.load(stream)
    with open_regular(root / "contexts.json") as stream: contexts = json.load(stream)
    dataset = PreparedDataset.opened(np.load(root / "integers.npy", mmap_mode="r", allow_pickle=False),
        np.load(root / "floats.npy", mmap_mode="r", allow_pickle=False), sidecar)
    rows_by_id = {}; indexes_by_id = {}
    for index in range(len(dataset)):
        row = _row(dataset, index); identity = row["instrument_id"]
        if row["listed_at"] and row["dt_ny"] < row["listed_at"]:
            continue
        rows_by_id.setdefault(identity, {})[row["dt_ny"].isoformat()] = row
        indexes_by_id.setdefault(identity, []).append(index)
    benchmark = rows_by_id.get(payload["universe"]["benchmark_id"], {})
    events = []; funnel = Counter(); definition_funnels = {}; calls = 0; event_bytes = 0; started = time.monotonic(); last = {}
    sessions = payload["sessions"]; session_index = {day: index for index, day in enumerate(sessions)}
    def check():
        if cancel_check(): return True
        if (time.monotonic() - started >= spec.budget.max_duration_seconds
                or (deadline and datetime.now(UTC) >= deadline)):
            raise service.ResearchError("signal_time_budget", "The approved signal computation time is exhausted")
        return False
    for definition in payload["definitions"]:
        before_funnel = funnel.copy()
        identity = definition["identity"]; artifact = None
        if identity.get("runtime_artifact_id"):
            artifact = SimpleNamespace(**definition["artifact"])
            if digest(artifact.storage_path) != identity["artifact_sha256"]:
                raise service.ResearchError("runtime_integrity_failed", "Signal runtime hash changed")
        elif any(identity[key] != getattr(quant_kernel, attribute) for key, attribute in
                (("build_id", "BUILD_ID"), ("abi_version", "ABI_VERSION"), ("kernel_version", "KERNEL_VERSION"))):
            raise service.ResearchError("signal_runtime_changed", "Installed signal runtime differs from approval")
        if not artifact and not any(item["strategy_type"] == definition["runtime"]["strategy_type"]
                and item["algorithm_revision"] == identity["algorithm_revision"] for item in quant_kernel.catalog()):
            raise service.ResearchError("signal_algorithm_changed", "Installed signal algorithm revision differs from approval")
        runtime = copy.deepcopy(definition["runtime"])
        for day_string in sessions:
            if check(): raise service.ResearchError("signal_cancelled", "Signal study was cancelled")
            day = date.fromisoformat(day_string); eligible = []; latest = {}
            for instrument_id in payload["universe"]["instrumentIds"]:
                rows = rows_by_id.get(instrument_id, {}); row = rows.get(day_string)
                funnel["instrument_sessions"] += 1
                if row is None: funnel["missing_session"] += 1; continue
                history = [index for index in indexes_by_id[instrument_id] if dataset.integers[index, 3] <= day.toordinal()]
                row = {**row, "history_sessions": len(history)}
                if len(history) < max(1, definition["history_length"]): funnel["insufficient_history"] += 1; continue
                if any(row.get(field) is None for field in definition["required_features"]): funnel["missing_feature"] += 1; continue
                if any(row.get(field) is None or row[field] <= 0 for field in ("open", "high", "low", "close")):
                    funnel["invalid_price"] += 1; continue
                prices = dataset.floats[np.ix_(history, [F[key] for key in ("open", "high", "low", "close")])]
                if (not np.isfinite(prices).all() or np.any(prices <= 0)
                        or np.any(prices[:, 1] < np.max(prices, axis=1)) or np.any(prices[:, 2] > np.min(prices, axis=1))):
                    funnel["invalid_price_history"] += 1; continue
                if spec.universe_policy and not point_in_time_entry_eligible(row, spec.universe_policy.model_dump(by_alias=True))[0]:
                    funnel["outside_universe"] += 1; continue
                eligible.append(instrument_id); latest[row["symbol"]] = row
            calls += 1
            if calls > spec.budget.max_prefix_calls: raise service.ResearchError("signal_prefix_budget", "Prefix computation budget exhausted")
            if progress: progress({"prefix_calls": calls, "events": len(events), "statistic_cells": 0})
            if not eligible: continue
            risk = runtime["params"].get("risk", {})
            context = contexts.get(risk.get("market_filter_symbol")) if risk.get("market_filter_enabled") else None
            prefix = prefix_dataset(dataset, day, eligible, context)
            runtime["params"]["universe"] = {"selection_mode": "explicit", "symbols": sorted(latest)}
            if artifact:
                with tempfile.TemporaryDirectory(prefix="quant-signal-prefix-") as temporary:
                    np.save(Path(temporary, "integers.npy"), prefix.integers, allow_pickle=False)
                    np.save(Path(temporary, "floats.npy"), prefix.floats, allow_pickle=False)
                    Path(temporary, "sidecar.json").write_text(json.dumps(prefix.sidecar, allow_nan=False))
                    remaining = spec.budget.max_duration_seconds - (time.monotonic() - started)
                    if deadline: remaining = min(remaining, (deadline - datetime.now(UTC)).total_seconds())
                    result = run_observe(artifact, temporary, runtime, timeout=max(1, min(120, remaining)),
                        cancel_check=check, name="quant-signal-" + payload["step_id"])
            else:
                result = dict(quant_kernel.observe_market(prefix, runtime))
            observations = result["observations"]
            if not isinstance(observations, list) or len(observations) > len(eligible) * 32:
                raise service.ResearchError("invalid_signal_output", "Observation output exceeds approved bounds")
            keys = set()
            for observed in observations:
                symbol = observed.get("symbol"); direction = observed.get("direction"); event_type = observed.get("event_type")
                if symbol not in latest or direction not in {"bullish", "bearish"} or not isinstance(event_type, str) or not 0 < len(event_type) <= 128 or observed.get("event_kind") not in {"event", "condition"}:
                    raise service.ResearchError("invalid_signal_output", "Observation identity or direction is invalid")
                key = (symbol, direction, event_type)
                if key in keys: raise service.ResearchError("invalid_signal_output", "Duplicate observation identity")
                keys.add(key); funnel["generated"] += 1
                if direction not in spec.directions: funnel["excluded_direction"] += 1; continue
                metadata = service.json_value(observed.get("metadata", {}))
                if len(json.dumps(metadata, allow_nan=False)) > 16384:
                    raise service.ResearchError("invalid_signal_output", "Observation evidence exceeds its limit")
                strength = metadata.get("strength")
                if strength is not None and (not isinstance(strength, dict)
                        or not isinstance(strength.get("score"), (float, int))
                        or isinstance(strength["score"], bool) or not math.isfinite(strength["score"])
                        or not 0 <= strength["score"] <= 100 or not isinstance(strength.get("passes_threshold"), bool)):
                    raise service.ResearchError("invalid_signal_output", "Signal strength requires a finite score from 0 to 100 and an explicit threshold result")
                if strength is not None and not strength.get("passes_threshold"):
                    funnel["below_threshold"] += 1; continue
                instrument_id = latest[symbol]["instrument_id"]
                event = {"definition_key": definition["key"], "instrument_id": instrument_id, "symbol": symbol,
                    "origin_date": day_string, "observed_at": payload["universe"]["closes_at"][day_string],
                    "direction": direction, "event_type": event_type,
                    "event_kind": observed["event_kind"], "metadata": metadata}
                event["event_id"] = service.canonical_hash({"definition_key": definition["key"],
                    "identity": identity, "params_hash": definition["params_hash"],
                    "instrument_id": instrument_id, "origin_date": day_string, "direction": direction, "event_type": event_type})
                dedupe_key = (definition["key"], instrument_id, direction, event_type)
                included = dedupe_key not in last or session_index[day_string] - last[dedupe_key] >= spec.dedupe_sessions
                event["included"] = included
                if included: last[dedupe_key] = session_index[day_string]
                funnel["included" if included else "deduplicated"] += 1
                event["labels"] = labels_for_event(event, rows_by_id[instrument_id], benchmark, sessions, dataset.sidecar.get("corporate_actions", []))
                event_bytes += len(json.dumps(event, allow_nan=False).encode("utf-8"))
                if event_bytes > 128 * 1024 * 1024:
                    raise service.ResearchError("signal_evidence_limit", "Signal facts exceed the 128 MiB evidence limit")
                for horizon, label in event["labels"].items(): funnel[f"h{horizon}:{label['status']}"] += 1
                events.append(event)
                if len(events) > spec.budget.max_events: raise service.ResearchError("signal_event_budget", "Signal event budget exhausted")
        definition_funnels[definition["key"]] = dict(funnel - before_funnel)
    cells = len(sessions) * len(payload["definitions"]) * len(spec.directions) * 5 * spec.statistics.replicates
    if progress: progress({"prefix_calls": calls, "events": len(events), "statistic_cells": cells})
    statistics = signal_statistics.infer(events, sessions, [item["key"] for item in payload["definitions"]], spec.directions,
        spec.statistics, max_cells=spec.budget.max_statistic_cells, cancel_check=check)
    report = {"schema_version": 1, "kind": "signal_effectiveness", "attempt_id": payload.get("attempt_id"),
        "phase": payload["phase"], "window": payload["window"],
        "dataset_sha256": payload["dataset_sha256"], "definitions": [{key: value for key, value in item.items() if key != "artifact"} for item in payload["definitions"]],
        "funnel": dict(funnel), "definition_funnels": definition_funnels, "statistics": statistics, "events": events,
        "semantics": {"entry": "next_valid_session_open", "exit": "hth_exchange_session_close", "price_return": True,
            "cash_dividends_included": False, "short_execution_modeled": False, "dedupe_sessions": spec.dedupe_sessions},
        "usage": {"prefix_calls": calls, "events": len(events), "statistic_cells": statistics["statistic_cells"], "elapsed_seconds": time.monotonic() - started}}
    if check(): raise service.ResearchError("signal_cancelled", "Signal study was cancelled before publication")
    evidence = root / "result.json"
    temporary = root / (".result-" + uuid4().hex)
    serialized = json.dumps(report, allow_nan=False).encode("utf-8")
    if len(serialized) > 128 * 1024 * 1024:
        raise service.ResearchError("signal_evidence_limit", "Signal report exceeds the 128 MiB evidence limit")
    temporary.write_bytes(serialized); temporary.replace(evidence)
    return {"summary": {key: value for key, value in report.items() if key != "events"},
        "evidence": {"path": str(evidence), "sha256": digest(evidence), "uri": "quant://research-step/" + payload["step_id"] + "/signals"}}


def read_evidence(db, topic_id, step_id, offset=0, limit=50):
    """Read published facts only; no filesystem location crosses the API boundary."""
    from src.models.tables import ResearchPlan, ResearchStep
    from src.research.artifact_runtime import storage_root, open_regular
    service = _services()
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise service.ResearchError("invalid_pagination", "Offset must be nonnegative and limit must be between 1 and 100", 422)
    step = service.get(db, ResearchStep, step_id)
    if step.topic_id != topic_id or step.executor_type != "signal":
        raise service.ResearchError("not_found", "Signal evidence was not found for this topic", 404)
    plan = service.get(db, ResearchPlan, step.plan_id)
    attempts = (step.input_manifest or {}).get("attempts", [])
    saved = (step.output_manifest or {}).get("study_result")
    if not plan.approved_at or not saved or not attempts or attempts[-1]["status"] != "completed":
        raise service.ResearchError("signal_evidence_unavailable", "Signal computation has no published completed result", 409)
    window = plan.spec.get("sealed_holdout") if step.step_type == "holdout" else plan.spec["window"]
    if window is None or (step.step_type == "holdout" and not step.output_manifest.get("opened_at")):
        raise service.ResearchError("sealed_holdout", "Signal holdout evidence is not open", 403)
    service.guard_window(db, window["startDate"], window["endDate"])
    evidence = saved["evidence"]
    expected = storage_root() / "signal-studies" / str(step.id) / "result.json"
    try:
        if Path(evidence["path"]) != expected or expected.resolve(strict=True) != expected:
            raise service.ResearchError("signal_evidence_invalid", "Signal evidence is outside its managed location")
        # Hash and parse the same regular file descriptor, without following a final symlink.
        with open_regular(expected, max_size=128 * 1024 * 1024) as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
            if checksum != evidence["sha256"]:
                raise service.ResearchError("signal_evidence_invalid", "Signal evidence checksum changed")
            stream.seek(0)
            report = json.load(stream)
    except (OSError, json.JSONDecodeError) as exc:
        raise service.ResearchError("signal_evidence_invalid", "Signal evidence is unavailable or invalid") from exc
    summary = {key: value for key, value in report.items() if key != "events"}
    if (summary != saved["summary"] or summary.get("attempt_id") != attempts[-1]["id"]
            or summary.get("window") != window
            or summary.get("phase") != ("confirmation" if step.step_type == "holdout" else "exploratory")
            or not summary.get("dataset_sha256") or not isinstance(report.get("events"), list)):
        raise service.ResearchError("signal_evidence_invalid", "Signal evidence differs from its published attempt")
    events = report["events"]; end = min(offset + limit, len(events))
    # This linear descriptive view does not repeat inference or modify the receipt.
    summary = copy.deepcopy(summary)
    statistics = summary["statistics"]
    all_events = signal_statistics.descriptive_statistics(events,
        [item["key"] for item in summary["definitions"]],
        sorted({item["direction"] for item in statistics["hypotheses"]}))
    for hypothesis in statistics["hypotheses"]:
        hypothesis["all_events"] = all_events[hypothesis["key"]]
    return {"offset": offset, "limit": limit, "total": len(events), "items": events[offset:end],
        "next_offset": end if end < len(events) else None, "summary": summary, "sha256": checksum}
