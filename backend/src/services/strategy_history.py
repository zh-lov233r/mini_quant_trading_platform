"""Family history and admission. The execution pointer is independent of main."""
from hashlib import sha256
import json
import math

import quant_kernel
from sqlalchemy import select, text
from sqlalchemy.orm import load_only

from src.models.tables import (BacktestJob, ExperimentCandidate, ResearchExperiment, SignalScanPlan,
                               Strategy, StrategyRun, StrategyVersionEvent as Event)
from src.schemas.strategy_history import HistoryOut, ReplayOut, RunOut
from src.services import native_replay
from src.services.research_read_service import sealed_windows, window_sealed
from src.services.strategy_evidence_service import _rules
from src.services.strategy_family_service import _origins, _selection, strategy_output
from src.services.strategy_merge import ancestors, merge_preview
from src.services.strategy_registry import (build_strategy_catalog, require_strategy_algorithm,
                                            strategy_execution_issue)
from src.services.strategy_service import (StrategyCreateConflictError as Conflict, _lock_family,
                                           derive_strategy_version, set_current_strategy)


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, default=str, allow_nan=False).encode()).hexdigest()


def get_version(db, identity):
    row = db.get(Strategy, identity)
    if not row:
        raise LookupError("strategy not found")
    return row


def _publish_token(db, target, current):
    plans = []
    for plan in db.scalars(select(SignalScanPlan).where(
            SignalScanPlan.version_policy == "current").order_by(SignalScanPlan.id)):
        if any(item["strategy_key"] == target.strategy_key for item in _selection(plan)):
            plans.append([plan.id, plan.name, plan.enabled, plan.updated_at, plan.market, plan.basket_id, plan.strategies])
    return fingerprint([target.id, current, plans])


def _run_summary(run):
    summary = run.summary_metrics
    metrics = {k: summary[k] for k in ("total_return", "max_drawdown", "sharpe", "trade_count",
               "total_transaction_cost") if isinstance(summary.get(k), (float, int)) and math.isfinite(summary[k])}
    costs = summary.get("cost_model") or {}
    conditions = (f"{run.window_start} – {run.window_end} · {summary.get('universe_size', '?')} symbols "
                  f"#{fingerprint(summary.get('symbols_loaded'))[:10]} · {run.benchmark_symbol or '—'} · "
                  f"{run.initial_cash} · commission {costs.get('commission_bps', '?')} bps "
                  f"(min {costs.get('commission_min', '?')}) · slippage {costs.get('slippage_bps', '?')} bps · "
                  f"data {(summary.get('replay_input_sha256') or summary.get('research_data_fingerprint') or '—')[:12]}")
    return RunOut(id=run.id, strategy_id=run.strategy_id, window_start=run.window_start,
                  window_end=run.window_end, metrics=metrics, conditions=conditions,
                  replayable=bool(summary.get("replay_manifest")))


def _manual_runs(db, ids):
    # Trial overrides belong to candidates, not to the carrier strategy.
    return (select(StrategyRun).join(BacktestJob, BacktestJob.run_id == StrategyRun.id)
            .where(StrategyRun.strategy_id.in_(ids), StrategyRun.mode == "backtest",
                   StrategyRun.status == "completed", BacktestJob.source == "manual", BacktestJob.status == "completed",
                   StrategyRun.window_start.is_not(None), StrategyRun.window_end.is_not(None)))


def _evidence_key(version, run):
    return fingerprint([version.id, version.params, version.algorithm_revision, quant_kernel.BINARY_SHA256,
        run.id, run.window_start, run.window_end, run.initial_cash, run.benchmark_symbol,
        run.config_snapshot, run.strategy_version, run.summary_metrics.get("kernel"),
        run.summary_metrics.get("cost_model"), run.summary_metrics.get("replay_input_sha256"),
        run.summary_metrics.get("replay_manifest")])


class Family:
    def __init__(self, db, target):
        self.db = db
        self.target = target
        self.versions = {v.id: v for v in db.scalars(select(Strategy).where(
            Strategy.strategy_key == target.strategy_key).order_by(Strategy.version)
            .execution_options(populate_existing=True))}
        self.current = next((v.id for v in self.versions.values() if v.is_current), None)
        self.events = list(db.scalars(select(Event).where(Event.strategy_id.in_(self.versions)).order_by(Event.id)))
        self.refs = {}
        self.parents = {v.id: [v.parent_strategy_id] if v.parent_strategy_id in self.versions else []
                        for v in self.versions.values()}
        self.admitted = set()
        for event in self.events:
            if event.action == 'admit':
                self.admitted.add(event.strategy_id)
                self.refs['branch', 'main'] = event.strategy_id
            elif event.action == 'tag':
                self.refs['tag', event.ref_name] = event.strategy_id
            elif event.ref_name:
                self.refs['branch', event.ref_name] = event.strategy_id
            if event.action == 'merge':
                self.parents[event.strategy_id].append(event.second_parent_id)
        self.main = self.refs.get(('branch', 'main'))

    def verified(self, *, check_archive=False):
        windows = sealed_windows(self.db)
        verified = set()

        def accept(version, run):
            if check_archive and version.id == self.target.id:
                native_replay.guard_replay_windows(self.db, run)
                native_replay.verify_archive(run.summary_metrics["replay_manifest"])
            verified.add(version.id)

        last = {e.strategy_id: e for e in self.events if e.action == 'verify'}
        if last:
            ids = [event.run_id for event in last.values()]
            for run in self.db.scalars(_manual_runs(self.db, self.versions).where(StrategyRun.id.in_(ids))):
                event = last[run.strategy_id]
                version = self.versions[run.strategy_id]
                if (event.details["result"]["matched"] and not window_sealed(windows, run.window_start, run.window_end)
                        and not strategy_execution_issue(version)
                        and event.details["scope"] == _evidence_key(version, run)):
                    accept(version, run)
        # A saved, integrated research result identifies the exact promoted version. A copied
        # metadata.research_lineage value or a successful run on another strategy is insufficient.
        origins = _origins(self.db, list(self.versions.values()))
        adopted = [identity for identity, origin in origins.items() if origin["kind"] == "adopted"]
        if adopted:
            rows = self.db.execute(select(ExperimentCandidate, ResearchExperiment.run_manifest)
                .join(ResearchExperiment, ResearchExperiment.id == ExperimentCandidate.experiment_id)
                .where(ExperimentCandidate.promoted_strategy_id.in_(adopted)))
            for candidate, manifest in rows:
                version = self.versions[candidate.promoted_strategy_id]
                proof = candidate.aggregate_metrics.get('verification') or {}
                origin = origins[version.id]
                if (proof.get("status") == "completed" and not strategy_execution_issue(version)
                        and _rules(candidate.params) == _rules(version.params)
                        and manifest.get("algorithmRevision") == version.algorithm_revision
                        and origin.get("verification_run_id")):
                    run = self.db.get(StrategyRun, origin["verification_run_id"])
                    kernel = run.summary_metrics.get("kernel", {})
                    if (run.status == "completed" and run.summary_metrics.get("replay_manifest")
                            and kernel.get("build_id") == quant_kernel.BUILD_ID
                            and kernel.get("binary_sha256") == quant_kernel.BINARY_SHA256
                            and kernel.get("strategy_revision") == version.algorithm_revision
                            and _rules(candidate.params) == {k: run.config_snapshot.get(k) for k in _rules(candidate.params)}
                            and self.db.scalar(select(BacktestJob.id).where(BacktestJob.run_id == run.id,
                                BacktestJob.source == "verification", BacktestJob.status == "completed"))):
                        accept(version, run)
        return verified

    def history(self):
        windows = sealed_windows(self.db)
        runs = self.db.scalars(_manual_runs(self.db, self.versions).options(load_only(
            StrategyRun.id, StrategyRun.strategy_id, StrategyRun.window_start, StrategyRun.window_end,
            StrategyRun.benchmark_symbol, StrategyRun.initial_cash, StrategyRun.summary_metrics))
            .order_by(StrategyRun.created_at.desc(), StrategyRun.id))
        summaries = [_run_summary(row) for row in runs if not window_sealed(windows, row.window_start, row.window_end)]
        visible = {s.id for s in summaries}
        return HistoryOut(versions=[strategy_output(v) for v in self.versions.values()],
            refs=[dict(kind=k, name=n, strategy_id=i) for (k, n), i in sorted(self.refs.items())],
            events=[dict(action=e.action, strategy_id=e.strategy_id, message=e.message,
                         second_parent_id=e.second_parent_id, run_id=e.run_id, created_at=e.created_at)
                    for e in self.events if not e.run_id or e.run_id in visible],
            verified_ids=sorted(self.verified()), released_ids=sorted(self.admitted), current_id=self.current,
            preview_token=_publish_token(self.db, self.target, self.current), runs=summaries)

    def preview(self, branch, choices=None):
        source_id = self.refs.get(('branch', branch))
        if not source_id or self.main != self.target.id or branch == 'main':
            raise Conflict("branch_changed")
        return merge_preview(self.versions, self.parents, self.target, self.versions[source_id], choices)

    def derive(self, action, payload, key, event):
        params = self.target.params
        revision = None
        if action == "commit":
            if payload.branch and (payload.branch == "main" or
                    self.refs.get(("branch", payload.branch)) != self.target.id):
                raise Conflict("branch_changed")
            event.ref_name = payload.branch
            params = payload.params
        elif action == "upgrade":
            revision = next(item["algorithm_revision"] for item in build_strategy_catalog()
                            if item["strategy_type"] == self.target.strategy_type)
            if revision == self.target.algorithm_revision:
                raise Conflict("already_current_algorithm")
            params = payload.params if payload.params is not None else self.target.params
            # Prune only the retired field in the proposed draft. Validate any
            # explicitly edited payload as submitted.
            retired = {("support_resistance", 13): "min_line_span_sessions",
                       ("trend", 2): "atr_multiplier"}.get((self.target.strategy_type, revision))
            if payload.params is None and retired and retired in params.get("signal", {}):
                params = {**params, "signal": {k: v for k, v in params["signal"].items()
                                              if k != retired}}
        elif action == "revert":
            source = self.versions.get(payload.source_id)
            if (self.main != self.target.id or not source or source.id == self.target.id
                    or source.id not in ancestors(self.target.id, self.parents)
                    or source.strategy_type != self.target.strategy_type):
                raise Conflict("invalid_revert_source")
            require_strategy_algorithm(source)
            params = source.params
            event.details["restores"] = str(source.id)
        elif action == "merge":
            preview = self.preview(payload.branch, payload.choices)
            if preview.fast_forward or (preview.source_id, preview.base_id) != (payload.source_id, payload.base_id):
                raise Conflict("branch_changed")
            event.second_parent_id = preview.source_id
            event.details.update(base=str(preview.base_id), choices=payload.choices, branch=payload.branch)
            params = preview.params
        result = derive_strategy_version(self.db, self.target.id, params=params,
            description=getattr(payload, 'description', None), idempotency_key='journal:' + fingerprint(key),
            commit=False, verified_algorithm_revision=revision)
        event.strategy_id = result.id
        return strategy_output(result)

    def record(self, action, payload, key, event):
        from src.research.retention import protect_run, protect_strategy_evidence

        target = self.target
        if action in {"upgrade", "revert", "merge", "commit"}:
            return self.derive(action, payload, key, event)
        if action == "refs":
            if payload.name.casefold() == "main" or (payload.kind, payload.name) in self.refs:
                raise Conflict("reference_exists_or_reserved")
            event.action, event.ref_name = payload.kind, payload.name
            event.message = payload.name
            if payload.kind == "tag":
                protect_strategy_evidence(self.db, target.id, 'tag')
            return {"ok": True}
        if action in {"replay", "verify"}:
            run = self.db.scalar(_manual_runs(self.db, [target.id]).where(
                StrategyRun.id == payload.run_id).with_for_update(of=StrategyRun))
            if not run or window_sealed(sealed_windows(self.db), run.window_start, run.window_end):
                raise Conflict("run_unavailable")
            if action == "verify":
                require_strategy_algorithm(target)
                if (run.strategy_version != target.version or run.summary_metrics.get("strategy_type") != target.strategy_type
                        or any(run.config_snapshot.get(k) != v for k, v in _rules(target.params).items())):
                    raise Conflict("run_rules_changed")
            native_replay.guard_replay_windows(self.db, run)
            result = ReplayOut.model_validate(native_replay.replay_run(run))
            if result.source_run_id != run.id:
                raise Conflict("wrong_replay_source")
            if action == "verify":
                if result.algorithm_revision != target.algorithm_revision or result.binary_sha256 != quant_kernel.BINARY_SHA256:
                    raise Conflict("algorithm_build_changed")
                event.details["scope"] = _evidence_key(target, run)
                protect_run(self.db, run.id, 'verification')
            event.run_id = run.id
            event.message = "matched" if result.matched else "mismatch"
            event.details["result"] = result.model_dump(mode="json")
            return result
        require_strategy_algorithm(target)
        if target.status == "archived" or target.id not in self.verified(check_archive=True):
            raise Conflict("formal_verification_required")
        if action == "admit":
            if self.main != payload.expected_main_id or self.main == target.id:
                raise Conflict("main_changed")
            if self.main and self.main not in ancestors(target.id, self.parents):
                raise Conflict("merge_required")
            event.details["previous_main"] = str(self.main) if self.main else None
            protect_strategy_evidence(self.db, target.id, 'admit')
        elif action == "publish":
            if target.id not in self.admitted:
                raise Conflict("admission_required")
            # Prevent a new matching plan from appearing between validation and commit.
            if self.db.get_bind().dialect.name == "postgresql":
                self.db.execute(text("LOCK TABLE signal_scan_plans IN SHARE MODE"))
            if payload.preview_token != _publish_token(self.db, target, self.current):
                raise Conflict("publication_preview_changed")
            event.details["previous_current"] = str(self.current) if self.current else None
            set_current_strategy(self.db, target.id, commit=False)
        else:
            raise ValueError("unknown transition")
        return strategy_output(target)


def change(db, identity, action, payload, key):
    target = get_version(db, identity)
    _lock_family(db, target)
    digest = fingerprint([action, identity, payload.model_dump(mode="json")])
    prior = db.scalar(select(Event).where(Event.request_key == key))
    if prior:
        if prior.request_hash != digest:
            raise Conflict("idempotency_key_reused")
        if prior.run_id:
            run = db.get(StrategyRun, prior.run_id)
            if window_sealed(sealed_windows(db), run.window_start, run.window_end):
                raise Conflict("run_unavailable")
            native_replay.guard_replay_windows(db, run)
            return ReplayOut.model_validate(prior.details["result"])
        return {"ok": True} if action == "refs" else strategy_output(get_version(db, prior.strategy_id))
    family = Family(db, target)
    details = {"actor": "local_browser", "source": str(identity),
               "algorithm_revision": target.algorithm_revision, "binary_sha256": quant_kernel.BINARY_SHA256}
    event = Event(strategy_id=identity, action=action, request_key=key, request_hash=digest,
                  message=getattr(payload, "message", None) or getattr(payload, "description", None) or action,
                  details=details)
    response = family.record(action, payload, key, event)
    if event.strategy_id != target.id:
        event.details["algorithm_revision"] = response.algorithm_revision
    db.add(event)
    db.flush()
    return response
