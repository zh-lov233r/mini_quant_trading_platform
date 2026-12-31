"""One content-addressed market snapshot shared by original and candidate runtimes."""
from contextlib import contextmanager
from datetime import date, timedelta
from hashlib import sha256
import portalocker
import json
import os
from pathlib import Path
import shutil
from time import perf_counter
from types import SimpleNamespace
from uuid import uuid4
import numpy as np
from sqlalchemy import select
from src.models.tables import ResearchPlan, ResearchStep, ExperimentTrial
from src.research.artifact_runtime import storage_root, digest, artifact_catalog
from src.research.service import ResearchError, canonical_hash, json_value, guard_window
from src.services.prepared_dataset_service import PreparedDataset, PreparedDatasetCache, PREPARED_INTEGER_INDEX, build_prepared_dataset_manifest, prepared_dataset_key
from src.services.columnar_market_data_loader import MarketDatasetPipeline, close_market_dataset, canonicalize_rows
from src.services.backtest_benchmark_service import BenchmarkDataError, load_benchmark_input


def frozen_universe_resolution(manifest, content_sha256):
    ids = manifest['instrument_ids']
    return {**manifest['universe'], 'instrument_ids': ids, 'instrument_count': len(ids),
        'instrument_set_hash': sha256(json.dumps(ids, separators=(',', ':')).encode()).hexdigest(),
        'membership_semantics': manifest['universe_membership_semantics'],
        'survivorship_bias_warning': manifest['universe_membership_semantics'] == 'current_active_snapshot',
        'research_input_fingerprint': content_sha256}


def support_market_symbols(manifest, plan_spec, candidate_params):
    """Only the existing SR contract declares this auxiliary market data input."""
    is_support = manifest.get("strategyType") == "support_resistance"
    risks = [params.get("risk", {}) for params in [manifest["baseParams"], *candidate_params]] if is_support else []
    baseline = manifest.get("baseline")
    if baseline and baseline["strategy_type"] == "support_resistance":
        risks.append(baseline["params"].get("risk", {}))
    space = plan_spec.get("parameter_space", {}) if is_support else {}
    can_enable = True in space.get("risk.market_filter_enabled", [])
    symbols = {risk["market_filter_symbol"] for risk in risks if risk.get("market_filter_enabled") or can_enable}
    if symbols or can_enable:
        symbols.update(space.get("risk.market_filter_symbol", []))
    return sorted(symbols)


def guard_frozen_windows(db, manifest):
    guard_window(db, *map(date.fromisoformat, manifest['date_range']))
    for field in ('support_market_context', 'profile_market_context'):
        if context := manifest.get(field):
            guard_window(db, *map(date.fromisoformat, context['source_date_range']))
    for window in (manifest.get('benchmark') or {}).get('windows', []):
        guard_window(db, *map(date.fromisoformat, window))


def authorize_geometry_trial(db, trial_id, run_id, supplied, start, end, params):
    """Bind an immutable snapshot to this live, approved research step before opening derived data."""
    from src.models.tables import ResearchExperiment, ResearchTopic
    from src.research.service import check_computation_budget
    bound = db.execute(select(ExperimentTrial, ResearchExperiment, ResearchPlan)
        .join(ResearchExperiment, ResearchExperiment.id == ExperimentTrial.experiment_id)
        .join(ResearchStep, ResearchStep.experiment_id == ResearchExperiment.id)
        .join(ResearchPlan, ResearchPlan.id == ResearchStep.plan_id)
        .join(ResearchTopic, ResearchTopic.id == ResearchPlan.topic_id)
        .where(ExperimentTrial.id == trial_id, ExperimentTrial.backtest_run_id == run_id,
               ExperimentTrial.status == 'running', ResearchExperiment.status.in_(['running', 'queued']),
               ResearchStep.status == 'running', ResearchStep.topic_id == ResearchTopic.id,
               ResearchPlan.approved_at.is_not(None), ResearchTopic.current_plan_id == ResearchPlan.id)
        .execution_options(populate_existing=True)).one_or_none()
    if bound is None:
        raise ResearchError('frozen_trial_unapproved', 'Frozen geometry requires a current approved research trial', 403)
    trial, experiment, plan = bound
    source = experiment.run_manifest
    expected_folder = 'comparison-' + plan.id if source.get('comparisonPlanId') else str(experiment.id)
    if (source.get('preparedDataset') != supplied or source.get('comparisonPlanId', plan.id) != plan.id
            or Path(supplied['artifact_dataset_path']) != storage_root() / 'datasets' / expected_folder
            or supplied['manifest'].get('research_scope_fingerprint') != source.get('approved_input_fingerprint')
            or prepared_dataset_key(supplied['manifest']) != supplied['key']
            or (trial.window_start, trial.window_end, trial.params) != (start, end, params)):
        raise ResearchError('dataset_identity_mismatch', 'Frozen dataset differs from this trial approval', 403)
    check_computation_budget(plan)
    guard_frozen_windows(db, supplied['manifest'])


def prepared_for_experiment(db, experiment):
    root = storage_root() / "datasets"; root.mkdir(parents=True, exist_ok=True)
    comparison_id = experiment.run_manifest.get('comparisonPlanId')
    dataset_id = f'comparison-{comparison_id}' if comparison_id else str(experiment.id)
    target = root / dataset_id
    with (root / (dataset_id + ".lock")).open("a") as lock:
        portalocker.lock(lock, portalocker.LOCK_EX)
        try:
            if not target.exists():
                if experiment.run_manifest.get('frozenReplay'):
                    raise ResearchError('frozen_replay_dataset_missing',
                        'Frozen replay snapshot is missing; restore its verified files before execution')
                from src.services.market_data_maintenance_service import acquire_market_data_read_lock
                from src.services.backtest_engine import _split_adjustments
                universe = experiment.run_manifest["universe"]
                ids = universe.get("instrumentIds")
                if not ids:
                    raise ResearchError("artifact_universe_not_frozen", "Artifact experiments require approved instrument IDs")
                spec = experiment.spec
                kinds = spec.get("sampleKinds", ["in_sample", "out_of_sample"])
                windows = [spec[key] for key, kind in (("inSample", "in_sample"), ("outOfSample", "out_of_sample"))
                    if kind in kinds and spec.get(key)]
                start = min(date.fromisoformat(window["startDate"]) for window in windows)
                end = max(date.fromisoformat(window["endDate"]) for window in windows)
                from src.services.strategy_registry import strategy_data_requirements
                artifact_id = experiment.run_manifest.get("runtimeArtifactId")
                candidate_history = (artifact_catalog(db, artifact_id)["history_length"] if artifact_id
                    else strategy_data_requirements(spec["strategyType"]).history_length)
                baseline = experiment.run_manifest.get("baseline")
                baseline_history = strategy_data_requirements(baseline["strategy_type"]).history_length if baseline else 0
                comparison_members = experiment.run_manifest.get('comparisonMembers', [])
                if comparison_members:
                    candidate_history = max(member['history_length'] for member in comparison_members)
                warmup_days = 400 if spec.get("universePolicy") or max(candidate_history, baseline_history) else 0
                coverage_start = start - timedelta(days=warmup_days)
                guard_window(db, coverage_start, end)
                manifest = build_prepared_dataset_manifest(strategy_type="research_frozen", universe=universe,
                    instrument_ids=ids, coverage_date_range=(coverage_start, end), requested_date_range=(start, end),
                    universe_policy=spec.get("universePolicy"))
                manifest["research_warmup_days"] = warmup_days
                # Research source reads may not widen into a sealed later window
                # merely to populate the ordinary whole-year performance cache.
                manifest['bounded_source_reads'] = True
                plan = db.scalar(select(ResearchPlan).join(ResearchStep, ResearchStep.plan_id == ResearchPlan.id)
                    .where(ResearchStep.experiment_id == experiment.id))
                acquire_market_data_read_lock(db, allow_draining=True,
                    required_scope='forward_only' if plan and plan.approved_at and not comparison_id else 'full')
                if plan and not comparison_id:
                    from src.research.schemas import PlanDraft
                    from src.research.preflight import check_plan, require_ready
                    step = db.scalar(select(ResearchStep).where(ResearchStep.experiment_id == experiment.id))
                    current = check_plan(db, PlanDraft.model_validate(plan.spec), plan.snapshot,
                        holdout=step.step_type == 'holdout', allow_draining=True)
                    require_ready(current)
                    if current['scope_fingerprint'] != experiment.run_manifest.get('approved_input_fingerprint'):
                        raise ResearchError('research_inputs_changed', 'Research inputs changed before freezing; approve a new snapshot')
                    manifest['research_scope_fingerprint'] = current['scope_fingerprint']
                candidate_params = list(db.scalars(select(ExperimentTrial.params).where(ExperimentTrial.experiment_id == experiment.id)))
                market_symbols = support_market_symbols(experiment.run_manifest, plan.spec if plan else {}, candidate_params)
                if comparison_members:
                    market_symbols = sorted({symbol for member in comparison_members for symbol in
                        support_market_symbols({'strategyType': member['strategy_type'], 'baseParams': member['params']}, {}, [])})
                from src.services.execution_profile_service import load_profile_market, profile_regime, require_profile_us_instruments
                configs = [experiment.run_manifest.get("baseParams", {}), *candidate_params]
                if baseline:
                    configs.append(baseline["params"])
                configs.extend(member["params"] for member in comparison_members)
                options = (plan.spec if plan else {}).get("parameter_space", {}).get("signal.execution_profile", [])
                configs.extend({"signal": {"execution_profile": name}} for name in options)
                profile_states = None
                if any(profile_regime(params) for params in configs):
                    source_start = start - timedelta(days=140)
                    guard_window(db, source_start, end)
                    require_profile_us_instruments(db, ids)
                    profile_states = load_profile_market(db, start, end)
                    manifest["profile_market_context"] = {"source_date_range": [source_start.isoformat(), end.isoformat()]}
                market_context = {}
                if market_symbols:
                    from src.services.support_resistance_risk_service import load_support_risk_context
                    # The shared loader needs 200 prior closes; its actual read window is part of the seal boundary.
                    guard_window(db, coverage_start - timedelta(days=600), end)
                    market_context = {symbol: load_support_risk_context(db,
                        {"market_filter_enabled": True, "market_filter_symbol": symbol}, coverage_start, end)
                        for symbol in market_symbols}
                    manifest["support_market_context"] = {"symbols": market_symbols,
                        "source_date_range": [(coverage_start - timedelta(days=600)).isoformat(), end.isoformat()]}
                actions = _split_adjustments(db, instrument_ids=ids, start_date=coverage_start, end_date=end)
                benchmark = None
                if spec.get("benchmarkSymbol"):
                    kinds = spec.get("sampleKinds", ["in_sample", "out_of_sample"])
                    benchmark_windows = [(date.fromisoformat(spec[key]["startDate"]), date.fromisoformat(spec[key]["endDate"]))
                        for key, kind in (("inSample", "in_sample"), ("outOfSample", "out_of_sample"))
                        if kind in kinds and spec.get(key)]
                    frozen_benchmark = experiment.run_manifest.get("benchmark") or {}
                    if frozen_benchmark and frozen_benchmark["symbol"] != spec["benchmarkSymbol"].upper():
                        raise BenchmarkDataError("benchmark_identity_mismatch", "Benchmark differs from the approved identity")
                    benchmark = load_benchmark_input(db, spec["benchmarkSymbol"],
                        min(window[0] for window in benchmark_windows), max(window[1] for window in benchmark_windows),
                        windows=benchmark_windows, instrument_id=frozen_benchmark.get("instrument_id"))
                    manifest["benchmark"] = {key: value for key, value in benchmark.items() if key != "closes"}
                pipeline = MarketDatasetPipeline(db, PreparedDatasetCache(), manifest, {}, actions)
                temporary = root / ("." + str(experiment.id) + "-" + uuid4().hex); temporary.mkdir()
                hashes = {}; chunks = []
                try:
                    if benchmark:
                        (temporary / "benchmark.json").write_text(json.dumps(benchmark, allow_nan=False, sort_keys=True))
                        hashes["benchmark.json"] = digest(temporary / "benchmark.json")
                    if profile_states is not None:
                        path = temporary / "profile-market.json"
                        path.write_text(json.dumps(profile_states, sort_keys=True), encoding="utf8")
                        hashes[path.name] = digest(path)
                    if market_context:
                        (temporary / "support-market.json").write_text(json.dumps(market_context, allow_nan=False, sort_keys=True))
                        hashes["support-market.json"] = digest(temporary / "support-market.json")
                    for index, chunk in enumerate(pipeline):
                        folder = temporary / str(index); folder.mkdir(); values = chunk.dataset
                        try:
                            np.save(folder / "integers.npy", values.integers, allow_pickle=False)
                            np.save(folder / "floats.npy", values.floats, allow_pickle=False)
                            (folder / "sidecar.json").write_text(json.dumps(json_value(values.sidecar), allow_nan=False))
                        finally:
                            close_market_dataset(values)
                        for filename in ("integers.npy", "floats.npy", "sidecar.json"):
                            hashes[f"{index}/{filename}"] = digest(folder / filename)
                        chunks.append(str(index))
                    metadata = {"manifest": manifest, "chunks": chunks, "hashes": hashes,
                        "key": prepared_dataset_key(manifest), "content_sha256": canonical_hash(hashes)}
                    (temporary / "metadata.json").write_text(json.dumps(metadata, allow_nan=False))
                    temporary.rename(target)
                finally:
                    pipeline.close()
                    if temporary.exists():
                        shutil.rmtree(temporary)
            metadata = json.loads((target / "metadata.json").read_text())
            replay = experiment.run_manifest.get('frozenReplay')
            if replay and (metadata['key'] != replay['dataset_key']
                    or metadata['content_sha256'] != replay['content_sha256']
                    or digest(target / 'metadata.json') != replay['metadata_sha256']):
                raise ResearchError('dataset_identity_mismatch', 'Frozen replay snapshot differs from its source approval')
            if metadata['manifest'].get('research_scope_fingerprint') != experiment.run_manifest.get('approved_input_fingerprint'):
                raise ResearchError('dataset_identity_mismatch', 'Frozen research input scope differs from its approved fingerprint')
            # A previously frozen snapshot may now overlap a newly sealed window.
            guard_frozen_windows(db, metadata['manifest'])
            prepared = {"manifest": metadata["manifest"], "key": metadata["key"], "artifact_dataset_path": str(target),
                "content_sha256": metadata["content_sha256"]}
            experiment.run_manifest = {**experiment.run_manifest, 'preparedDataset': prepared}
            return prepared
        finally:
            portalocker.unlock(lock)


class FrozenPipeline:
    def __init__(self, supplied, start_date, end_date, performance):
        verify_started = perf_counter()
        self.root = Path(supplied["artifact_dataset_path"])
        if self.root.is_symlink() or not self.root.resolve().is_relative_to(storage_root() / "datasets"):
            raise ResearchError("dataset_path_invalid", "Frozen research inputs must be in managed storage")
        self.metadata = json.loads((self.root / "metadata.json").read_text())
        if (self.metadata["manifest"] != supplied["manifest"] or self.metadata["key"] != supplied["key"]
                or self.metadata["content_sha256"] != supplied["content_sha256"]
                or canonical_hash(self.metadata["hashes"]) != supplied["content_sha256"]):
            raise ResearchError("dataset_identity_mismatch", "Frozen research snapshot metadata changed")
        # The hash map covers chunk bytes. Bind its complete order too, before replay.
        chunks = self.metadata["chunks"]
        if chunks != [str(index) for index in range(len(chunks))] or {
                path for path in self.metadata["hashes"] if "/" in path} != {
                f"{chunk}/{name}" for chunk in chunks for name in ("integers.npy", "floats.npy", "sidecar.json")}:
            raise ResearchError("dataset_identity_mismatch", "Frozen research chunk order or coverage changed")
        for relative, expected in self.metadata["hashes"].items():
            path = self.root / relative
            if path.is_symlink() or not path.resolve().is_relative_to(self.root.resolve()) or digest(path) != expected:
                raise ResearchError("dataset_integrity_failed", "Frozen research snapshot content changed")
        self.start = start_date - timedelta(days=supplied["manifest"]["research_warmup_days"])
        self.trial_start = start_date
        self.end = end_date
        first, last = map(date.fromisoformat, supplied["manifest"]["requested_date_range"])
        if not first <= start_date <= end_date <= last:
            raise ResearchError("dataset_range_invalid", "Trial is outside the frozen research snapshot")
        self.performance = performance
        self.performance["frozen_input_verify_ms"] = round((perf_counter() - verify_started) * 1000, 3)
        self.loaded_symbols: set[str] = set()

    def benchmark_input(self, symbol):
        identity = self.metadata["manifest"].get("benchmark")
        if not identity or identity["symbol"] != symbol.upper() or "benchmark.json" not in self.metadata["hashes"]:
            raise BenchmarkDataError("benchmark_not_frozen", "Benchmark must be part of the frozen approved inputs")
        benchmark = json.loads((self.root / "benchmark.json").read_text())
        if {key: value for key, value in benchmark.items() if key != "closes"} != identity:
            raise BenchmarkDataError("benchmark_identity_mismatch", "Frozen benchmark metadata differs from its manifest")
        return {**benchmark, "closes": [[day, value] for day, value in benchmark["closes"]
            if self.trial_start.isoformat() <= day <= self.end.isoformat()]}

    def profile_market(self):
        if "profile-market.json" not in self.metadata["hashes"]:
            raise ResearchError("market_context_not_frozen", "SPY execution-profile context is missing from the frozen dataset")
        states = json.loads((self.root / "profile-market.json").read_bytes())
        return {day: value for day, value in states.items() if self.trial_start.isoformat() <= day <= self.end.isoformat()}

    def support_risk_context(self, risk):
        if not risk.get("market_filter_enabled"):
            return {"market": {}}
        symbol = risk["market_filter_symbol"]
        approved = self.metadata["manifest"].get("support_market_context", {}).get("symbols", [])
        if symbol not in approved:
            raise ResearchError("market_context_not_frozen", "Market filter symbol is outside the frozen approved inputs")
        context = json.loads((self.root / "support-market.json").read_text())[symbol]
        return {"market": {day: values for day, values in context["market"].items()
            if self.start.toordinal() <= int(day) <= self.end.toordinal()}}

    def __iter__(self):
        for chunk in self.metadata["chunks"]:
            load_started = perf_counter()
            folder = self.root / chunk
            integers = np.load(folder / "integers.npy", mmap_mode="r", allow_pickle=False)
            floats = np.load(folder / "floats.npy", mmap_mode="r", allow_pickle=False)
            ordinals = integers[:, PREPARED_INTEGER_INDEX["dt_ordinal"]]
            selected = (ordinals >= self.start.toordinal()) & (ordinals <= self.end.toordinal())
            if not selected.any():
                continue
            # Candidate containers receive no future rows from another trial window.
            integer_slice = np.asfortranarray(integers[selected])
            float_slice = np.asfortranarray(floats[selected])
            sidecar = json.loads((folder / "sidecar.json").read_text())
            dataset = PreparedDataset.opened(integer_slice, float_slice, sidecar)
            sidecar.update(canonicalize_rows(dataset, compact_dictionaries=False), **dataset.mapping_sidecar())
            self.loaded_symbols.update(sidecar['symbols'][int(value)] for value in
                np.unique(integer_slice[:, PREPARED_INTEGER_INDEX['symbol_id']]))
            if "merger_settlements" not in sidecar:
                raise ResearchError("dataset_identity_mismatch", "Re-freeze inputs with reviewed merger terms")
            sidecar["merger_settlements"] = [
                event for event in sidecar["merger_settlements"]
                if self.trial_start.isoformat() <= event["date"] <= self.end.isoformat()
            ]
            sidecar["corporate_actions"] = [item for item in sidecar.get("corporate_actions", [])
                if self.start.isoformat() <= str(item[0]) <= self.end.isoformat()]
            integer_slice.flags.writeable = False; float_slice.flags.writeable = False
            self.performance["rows_loaded"] = self.performance.get("rows_loaded", 0) + len(dataset)
            self.performance.setdefault("chunk_load_ms", []).append({
                "cache_hit": True, "load_ms": round((perf_counter() - load_started) * 1000, 3),
            })
            yield SimpleNamespace(dataset=dataset, manifest={"date_range": [self.start.isoformat(), self.end.isoformat()]})

    def record_compute(self, *_):
        pass

    def close(self):
        pass
