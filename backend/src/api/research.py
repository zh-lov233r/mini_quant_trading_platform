from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer

from src.core.db import get_db
from src.models.tables import ExperimentCandidate, ExperimentRound, ExperimentTrial, ResearchExperiment
from src.schemas.research import ReportSectionOut, ExperimentCandidateOut, ExperimentOut, ExperimentRoundOut, TERMINAL_EXPERIMENT_STATUSES, TrialOut
from src.services.adaptive_research_service import list_candidates, list_rounds
from src.services.research_experiment_service import research_worker_snapshot, ExperimentNotFoundError, cancel_trial, list_experiments, list_trials
from src.services.backtest_job_service import delete_terminal_backtest_run
from src.api.backtests import BacktestDeleteOut


router = APIRouter(prefix="/api/research", tags=["research"])
class ResearchWorkerStatusOut(BaseModel):
    enabled: bool
    state: Literal["disabled", "idle", "running", "stopping", "failed"]
    configured_concurrency: int = Field(ge=1)
    active_trials: int = Field(ge=0)
    available_slots: int = Field(ge=0)
    queued_trials: int = Field(ge=0)
    checked_at: datetime


def _visible_experiments(db, items):
    from src.services.research_read_service import ensure_experiments_visible
    from src.research.service import ResearchError
    try:
        ensure_experiments_visible(db, items)
    except ResearchError as exc:
        raise HTTPException(exc.status, detail=exc.payload()) from exc
    return items


def _visible_experiment(db, experiment_id):
    # Trial/candidate/round reads need visibility, not the potentially huge saved report.
    experiment = db.get(ResearchExperiment, experiment_id, options=[defer(ResearchExperiment.report)])
    if experiment is None:
        raise ExperimentNotFoundError(str(experiment_id))
    return _visible_experiments(db, [experiment])[0]


def _experiment_out(experiment: ResearchExperiment) -> ExperimentOut:
    from src.services.research_report_view import report_preview
    return ExperimentOut(
        id=experiment.id,
        parentExperimentId=experiment.parent_experiment_id,
        studyKind=experiment.study_kind,
        researchTopicId=experiment.research_topic_id,
        status=experiment.status,
        spec=experiment.spec or {},
        runManifest=experiment.run_manifest or {},
        progress=experiment.progress or {},
        report=report_preview(experiment.report),
        errorCode=experiment.error_code,
        errorMessage=experiment.error_message,
        startedAt=experiment.started_at,
        finishedAt=experiment.finished_at,
        createdAt=experiment.created_at,
        updatedAt=experiment.updated_at,
    )


def _trial_out(trial: ExperimentTrial) -> TrialOut:
    deleted_at = (trial.metrics or {}).get("backtest_deleted_at")
    return TrialOut(
        id=trial.id,
        trialKey=trial.trial_key,
        ordinal=trial.ordinal,
        status=trial.status,
        sampleKind=trial.sample_kind,
        costScenario=trial.cost_scenario,
        params=trial.params or {},
        paramsHash=trial.params_hash,
        windowStart=trial.window_start,
        windowEnd=trial.window_end,
        costConfig=trial.cost_config or {},
        backtestRunId=trial.backtest_run_id,
        backtestDeletedAt=deleted_at,
        candidateId=trial.candidate_id,
        metrics=trial.metrics or {},
        attempt=trial.attempt,
        errorCode=trial.error_code,
        errorMessage=trial.error_message,
        cancelRequestedAt=trial.cancel_requested_at,
    )


def _round_out(item: ExperimentRound) -> ExperimentRoundOut:
    return ExperimentRoundOut(
        id=item.id,
        experimentId=item.experiment_id,
        ordinal=item.ordinal,
        status=item.status,
        proposal=item.proposal or {},
        validationIssues=item.validation_issues or [],
        resultSummary=item.result_summary or {},
        startedAt=item.started_at,
        finishedAt=item.finished_at,
    )


def _candidate_out(item: ExperimentCandidate) -> ExperimentCandidateOut:
    return ExperimentCandidateOut(
        id=item.id,
        experimentId=item.experiment_id,
        roundId=item.round_id,
        ordinal=item.ordinal,
        overrides=item.parameter_overrides or {},
        isBaseline=item.is_baseline,
        params=item.params or {},
        paramsHash=item.params_hash,
        rationale=item.rationale,
        aggregateMetrics=item.aggregate_metrics or {},
        paretoRank=item.pareto_rank,
        promotedStrategyId=item.promoted_strategy_id,
    )


@router.get("/experiments", response_model=list[ExperimentOut])
def get_research_experiments(
    db: Session = Depends(get_db),
    limit: int = Query(default=100, ge=1, le=500),
):
    return [_experiment_out(item) for item in list_experiments(db, limit=limit)]


@router.get("/worker-status", response_model=ResearchWorkerStatusOut)
def get_research_worker_status(request: Request, db: Session = Depends(get_db)):
    snapshot = research_worker_snapshot(None, db=db)
    snapshot["queued_trials"] = int(
        db.execute(
            select(func.count()).select_from(ExperimentTrial).where(ExperimentTrial.status == "queued")
        ).scalar_one()
    )
    snapshot["checked_at"] = datetime.now(timezone.utc)
    return ResearchWorkerStatusOut(**snapshot)


@router.get("/experiments/{experiment_id}", response_model=ExperimentOut)
def get_research_experiment(experiment_id: UUID, db: Session = Depends(get_db)):
    try:
        return _experiment_out(_visible_experiment(db, experiment_id))
    except ExperimentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="experiment not found") from exc


@router.get("/experiments/{experiment_id}/trials", response_model=list[TrialOut])
def get_research_trials(experiment_id: UUID, db: Session = Depends(get_db),
        offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int | None, Query(ge=1, le=500)] = None):
    try:
        experiment = _visible_experiment(db, experiment_id)
        return [_trial_out(item) for item in list_trials(db, experiment.id, offset=offset, limit=limit)]
    except ExperimentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="experiment not found") from exc


@router.post(
    "/experiments/{experiment_id}/trials/{trial_id}/cancel",
    response_model=TrialOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def cancel_research_trial(experiment_id: UUID, trial_id: UUID, db: Session = Depends(get_db)):
    try:
        return _trial_out(cancel_trial(db, experiment_id, trial_id))
    except ExperimentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="research trial not found") from exc


@router.get("/experiments/{experiment_id}/children", response_model=list[ExperimentOut])
def get_research_children(experiment_id: UUID, db: Session = Depends(get_db)):
    from src.services.support_resistance_validation_service import list_child_experiments

    parent = db.get(ResearchExperiment, experiment_id)
    if parent is None:
        raise HTTPException(status_code=404, detail="experiment not found")
    _visible_experiment(db, experiment_id)
    return [_experiment_out(item) for item in _visible_experiments(db, list_child_experiments(db, experiment_id))]


@router.get("/experiments/{experiment_id}/rounds", response_model=list[ExperimentRoundOut])
def get_research_rounds(experiment_id: UUID, db: Session = Depends(get_db)):
    try:
        experiment = _visible_experiment(db, experiment_id)
        return [_round_out(item) for item in list_rounds(db, experiment.id)]
    except ExperimentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="experiment not found") from exc


@router.get("/experiments/{experiment_id}/candidates", response_model=list[ExperimentCandidateOut])
def get_research_candidates(experiment_id: UUID, db: Session = Depends(get_db),
        offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int | None, Query(ge=1, le=500)] = None):
    try:
        experiment = _visible_experiment(db, experiment_id)
        return [_candidate_out(item) for item in list_candidates(db, experiment.id, offset=offset, limit=limit)]
    except ExperimentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="experiment not found") from exc


@router.delete(
    "/experiments/{experiment_id}/backtests/{run_id}",
    response_model=BacktestDeleteOut,
)
def delete_research_backtest(
    experiment_id: UUID,
    run_id: UUID,
    db: Session = Depends(get_db),
):
    experiment = db.execute(
        select(ResearchExperiment)
        .where(ResearchExperiment.id == experiment_id)
        .with_for_update()
    ).scalar_one_or_none()
    if experiment is None:
        raise HTTPException(status_code=404, detail="experiment not found")
    if experiment.status not in TERMINAL_EXPERIMENT_STATUSES:
        raise HTTPException(status_code=409, detail="active experiments cannot delete backtests")

    trial = db.execute(
        select(ExperimentTrial)
        .where(
            ExperimentTrial.experiment_id == experiment_id,
            ExperimentTrial.backtest_run_id == run_id,
        )
        .with_for_update()
    ).scalar_one_or_none()
    candidate = None
    expected_source: Literal["research", "verification"]
    if trial is not None:
        expected_source = "research"
    else:
        candidates = db.execute(
            select(ExperimentCandidate)
            .where(ExperimentCandidate.experiment_id == experiment_id)
            .with_for_update()
        ).scalars()
        candidate = next(
            (
                item
                for item in candidates
                if str(((item.aggregate_metrics or {}).get("verification") or {}).get("runId"))
                == str(run_id)
            ),
            None,
        )
        if candidate is None:
            raise HTTPException(status_code=404, detail="backtest does not belong to experiment")
        expected_source = "verification"

    try:
        delete_terminal_backtest_run(db, run_id, expected_source=expected_source)
        deleted_at = datetime.now(timezone.utc).isoformat()
        if trial is not None:
            trial.backtest_run_id = None
            trial.metrics = {**dict(trial.metrics or {}), "backtest_deleted_at": deleted_at}
        else:
            aggregate = dict(candidate.aggregate_metrics or {})
            verification = dict(aggregate.get("verification") or {})
            verification.update({"runId": None, "deletedAt": deleted_at})
            aggregate["verification"] = verification
            candidate.aggregate_metrics = aggregate
        db.flush()
        if (experiment.spec or {}).get("researchMode") == "adaptive_category":
            from src.services.adaptive_research_service import build_adaptive_report

            experiment.report = build_adaptive_report(db, experiment)
        else:
            from src.services.research_experiment_service import build_experiment_report

            experiment.report = build_experiment_report(db, experiment)
        db.commit()
    except LookupError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return BacktestDeleteOut(run_id=run_id)


@router.get("/experiments/{experiment_id}/report", response_model=dict)
def get_research_report(experiment_id: UUID, db: Session = Depends(get_db)):
    try:
        experiment = _visible_experiment(db, experiment_id)
    except ExperimentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="experiment not found") from exc
    if not experiment.report:
        raise HTTPException(
            status_code=409,
            detail={"code": "report_not_ready", "message": "Experiment report is not ready."},
        )
    return experiment.report


@router.get("/experiments/{experiment_id}/report/sections", response_model=ReportSectionOut)
def get_research_report_section(
    experiment_id: UUID,
    db: Session = Depends(get_db),
    source: Literal['report', 'spec', 'manifest'] = Query(default='report'),
    path: list[str] = Query(default=[], max_length=30),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=50),
):
    """Read a saved report chapter or appendix, checking visibility on every page."""
    from src.research.service import ResearchError
    from src.services.research_report_view import report_section
    try:
        experiment = _visible_experiment(db, experiment_id)
        document = getattr(experiment, {'report': 'report', 'spec': 'spec', 'manifest': 'run_manifest'}[source]) or {}
        if source == 'report' and not document:
            raise ResearchError('report_not_ready', 'Experiment report is not ready', 409)
        return report_section(document, path, offset, limit)
    except ExperimentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="experiment not found") from exc
    except ResearchError as exc:
        raise HTTPException(exc.status, detail=exc.payload()) from exc


@router.get("/experiments/{experiment_id}/report-artifacts/{artifact_kind}")
def download_research_report_artifact(
    experiment_id: UUID,
    artifact_kind: Literal["json", "markdownZh", "markdownEn", "pdfZh", "pdfEn"],
    db: Session = Depends(get_db),
):
    experiment = db.get(ResearchExperiment, experiment_id)
    if experiment is None:
        raise HTTPException(status_code=404, detail="experiment not found")
    _visible_experiment(db, experiment_id)
    files = (((experiment.run_manifest or {}).get("reportArtifacts") or {}).get("files") or {})
    item = files.get(artifact_kind) or {}
    raw_path = item.get("path")
    if not raw_path:
        raise HTTPException(status_code=409, detail={"code": "artifact_not_ready"})
    path = Path(str(raw_path)).resolve()
    root = Path(__file__).resolve().parents[3] / "output"
    try:
        path.relative_to(root.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=500, detail="invalid report artifact path") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="report artifact not found")
    media_type = "application/pdf" if artifact_kind.startswith("pdf") else (
        "application/json" if artifact_kind == "json" else "text/markdown; charset=utf-8"
    )
    return FileResponse(path, media_type=media_type, filename=path.name)


from src.research.schemas import ExperimentWorkspaceOut

@router.get("/experiments/{experiment_id}/workspace", response_model=ExperimentWorkspaceOut)
def get_experiment_workspace(experiment_id: UUID, db: Session = Depends(get_db)):
    from src.research.workbench import experiment_workspace
    from src.research.service import ResearchError
    try:
        return experiment_workspace(db, experiment_id)
    except ResearchError as exc:
        raise HTTPException(exc.status, detail=exc.payload()) from exc
