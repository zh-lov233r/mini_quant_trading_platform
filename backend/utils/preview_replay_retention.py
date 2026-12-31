"""Read-only inventory. Never deletes files or removes retention decisions."""
import json
import re

from sqlalchemy import func, select, text

from src.core.db import SessionLocal
from src.models.tables import (
    BacktestJob, ExperimentTrial, ResearchRetention, StrategyRun, StrategyVersionEvent,
)
from src.research.retention import pending_reviews
from src.services.native_replay import archive_files, archive_root


def preview(db):
    root = archive_root()
    if root.is_symlink() or not root.is_dir():
        raise ValueError('Managed replay archive missing or invalid')
    pending = db.scalar(select(func.count()).select_from(pending_reviews().subquery()))
    active = db.scalar(select(func.count()).select_from(BacktestJob).where(
        BacktestJob.status.in_(['queued', 'running'])))
    if active or pending:
        return dict(blocked=True, active_jobs=active, pending_reviews=pending)

    # Protect every live run, independent of whether a permanent retention decision exists.
    digest = StrategyRun.summary_metrics['replay_manifest'].as_string()
    protected = select(ResearchRetention.id).where(
        (ResearchRetention.run_id == StrategyRun.id) |
        (ResearchRetention.candidate_id == ExperimentTrial.candidate_id)).exists()
    event = select(StrategyVersionEvent.id).where(StrategyVersionEvent.run_id == StrategyRun.id).exists()
    manifests, pinned = set(), set()
    for key, trial_id, keep in db.execute(select(digest, ExperimentTrial.id, protected | event)
            .select_from(StrategyRun).outerjoin(ExperimentTrial, ExperimentTrial.backtest_run_id == StrategyRun.id)
            .where(digest.is_not(None))):
        manifests.add(key)
        if keep or trial_id is None:
            pinned.add(key)
    reports = root / 'reports'
    if reports.is_symlink():
        raise ValueError('Invalid replay report directory')
    for report in reports.glob('*.json'):
        if report.is_symlink() or not report.is_file():
            raise ValueError('Invalid replay report')
        pinned.add(json.loads(report.read_bytes())['manifest'])
    required = set()
    for key in sorted(manifests | pinned):
        required.update(archive_files(key))
    if any(path.is_symlink() or not path.is_file() for path in required):
        raise ValueError('Incomplete replay archive. Restore dependencies before any cleanup.')
    sizes = {p.name: p.stat().st_size for p in root.iterdir()
             if re.fullmatch('[0-9a-f]{64}', p.name) and p.is_file() and not p.is_symlink()}
    detached = sorted(set(sizes) - {p.name for p in required})
    return dict(blocked=False, manifest_count=len(manifests | pinned), pinned_count=len(pinned),
                shared_and_referenced_files=len(required), detached=detached,
                detached_bytes=sum(sizes[name] for name in detached))


def main():
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        target = db.execute(text('SELECT current_database() AS database, current_schema() AS schema')).mappings().one()
        print(json.dumps({**target, 'archive': str(archive_root()), 'preview': preview(db)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
