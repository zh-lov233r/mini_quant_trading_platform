"""Durable signal-step dispatch. Unknown execution is reconciled, never replayed."""
import asyncio
import copy
from datetime import UTC, datetime
import json
import logging
from pathlib import Path
import subprocess
from uuid import uuid4

from sqlalchemy import select

from src.core.db import SessionLocal
from src.models.tables import ResearchPlan, ResearchStep, ResearchTopic
from src.research import service as s


def _usage(step):
    return copy.deepcopy((step.input_manifest or {}).get('attempts', []))


def _save_attempt(step, attempts):
    step.input_manifest = {**(step.input_manifest or {}), 'attempts': attempts}


def claim(db):
    topics = list(db.scalars(select(ResearchTopic).where(ResearchTopic.status == 'running')
        .order_by(ResearchTopic.created_at).with_for_update(skip_locked=True)))
    for topic in topics:
        plan = s.get(db, ResearchPlan, topic.current_plan_id)
        if plan.spec.get('kind') != 'signal_effectiveness' or not plan.approved_at:
            continue
        step = db.scalar(select(ResearchStep).where(ResearchStep.plan_id == plan.id,
            ResearchStep.executor_type == 'signal', ResearchStep.status == 'ready').order_by(ResearchStep.sequence).with_for_update())
        if step is None:
            continue
        try:
            s.check_computation_budget(plan)
            from src.research.budgets import plan_budget
            calls = plan.snapshot['holdout_reserved'] if step.step_type == 'holdout' else plan.snapshot['initial_trial_count']
            budget = plan_budget(db, plan)
            available = budget['remaining'] + (budget['holdout_reserved'] if step.step_type == 'holdout' else 0)
            prior = list(db.scalars(select(ResearchStep).where(ResearchStep.plan_id == plan.id)))
            consumed_cells = sum(attempt.get('statistic_cells', 0) for item in prior for attempt in _usage(item))
            days = calls // len(plan.snapshot['definitions'])
            cells = days * len(plan.snapshot['definitions']) * len(plan.spec['directions']) * 5 * plan.spec['statistics']['replicates']
            if calls > available or consumed_cells + cells > plan.spec['budget']['max_statistic_cells']:
                raise s.ResearchError('signal_budget_exceeded', 'The approved remaining prefix or statistics budget cannot cover this attempt')
            if step.step_type == 'holdout':
                development = db.scalar(select(ResearchStep).where(ResearchStep.plan_id == plan.id, ResearchStep.sequence == 1))
                if development.status != 'completed':
                    raise s.ResearchError('holdout_not_ready', 'Complete development analysis before opening holdout')
                step.output_manifest = {**step.output_manifest, 'opened_at': datetime.now(UTC).isoformat(),
                    'definitions_hash': s.canonical_hash(plan.snapshot['definitions'])}
            attempts = _usage(step)
            lease = str(uuid4())
            attempts.append({'id': lease, 'status': 'running', 'reserved_prefix_calls': calls,
                'reserved_statistic_cells': cells, 'prefix_calls': 0, 'statistic_cells': 0,
                'started_at': datetime.now(UTC).isoformat()})
            _save_attempt(step, attempts)
            step.status, step.started_at = 'running', datetime.now(UTC)
            step.error_code = step.error_detail = None
            return step.id, lease
        except s.ResearchError as exc:
            step.status, step.error_code, step.error_detail = 'blocked', exc.code, str(exc)
            topic.status = 'waiting_user'
    return None


def progress(step_id, lease, values, session_factory=SessionLocal):
    with session_factory() as db:
        step = s.get(db, ResearchStep, step_id, lock=True)
        attempts = _usage(step)
        if not attempts or attempts[-1]['id'] != lease or step.status != 'running':
            raise s.ResearchError('signal_cancelled', 'The signal attempt is no longer active')
        attempts[-1].update({key: int(values[key]) for key in ('prefix_calls', 'statistic_cells') if key in values})
        _save_attempt(step, attempts)
        db.commit()


def stopped(step_id, lease, session_factory=SessionLocal):
    with session_factory() as db:
        step = s.get(db, ResearchStep, step_id)
        topic = s.get(db, ResearchTopic, step.topic_id)
        attempts = _usage(step)
        return (step.status != 'running' or topic.status != 'running' or topic.current_plan_id != step.plan_id
            or not attempts or attempts[-1]['id'] != lease)


def finish(db, step, lease, value=None, error=None):
    topic = s.get(db, ResearchTopic, step.topic_id, lock=True)
    db.refresh(step, with_for_update=True)
    attempts = _usage(step)
    if not attempts or attempts[-1]['id'] != lease:
        raise s.ResearchError('signal_attempt_stale', 'The signal attempt was replaced')
    cancelled = topic.status == 'cancelled' or step.status == 'cancelled'
    if value is not None:
        attempts[-1].update(value['summary']['usage'])
        attempts[-1]['status'] = 'completed'
        step.output_manifest = {**step.output_manifest, 'study_result': value}
        if cancelled:
            step.status = 'cancelled'
        # Otherwise the controller queues exactly one analysis task from the saved result.
    elif error is not None:
        attempts[-1]['status'] = 'cancelled' if cancelled else 'failed'
        step.status = 'cancelled' if cancelled else 'blocked'
        step.error_code, step.error_detail = getattr(error, 'code', 'signal_execution_failed'), str(error)[:2000]
        if not cancelled:
            topic.status = 'waiting_user'
    attempts[-1]['finished_at'] = datetime.now(UTC).isoformat()
    _save_attempt(step, attempts)


def process_next(session_factory=SessionLocal, shutdown_check=lambda: False):
    from src.research import signal_execution
    from src.research.artifact_runtime import digest
    with session_factory() as db:
        claimed = claim(db); db.commit()
    if claimed is None:
        return False
    step_id, lease = claimed
    try:
        with session_factory() as db:
            step = s.get(db, ResearchStep, step_id)
            plan = s.get(db, ResearchPlan, step.plan_id)
            payload = signal_execution.prepare(db, plan, step)
            from src.research.budgets import deadline
            expires = deadline(plan)
            payload = {**payload, 'deadline': expires.isoformat() if expires else None}
            step.input_manifest = {**step.input_manifest, 'payload_sha256': digest(Path(payload['directory']) / 'payload.json')}
            db.commit()
        value = signal_execution.execute({**payload, 'attempt_id': lease},
            cancel_check=lambda: shutdown_check() or stopped(step_id, lease, session_factory),
            progress=lambda values: progress(step_id, lease, values, session_factory))
        with session_factory() as db:
            finish(db, s.get(db, ResearchStep, step_id), lease, value=value); db.commit()
    except Exception as exc:
        # Worker boundary persists the failure and partial usage, including unexpected native errors.
        logging.exception('Signal study %s failed', step_id)
        with session_factory() as db:
            finish(db, s.get(db, ResearchStep, step_id), lease, error=exc); db.commit()
    return True


def recover(db):
    """Called only by the new owner of the database research-worker advisory lock."""
    from src.research.artifact_runtime import storage_root, open_regular, digest
    steps = list(db.scalars(select(ResearchStep).where(ResearchStep.executor_type == 'signal', ResearchStep.status == 'running')))
    for step in steps:
        if (step.output_manifest or {}).get('study_result'):
            continue
        attempts = _usage(step)
        if not attempts:
            raise s.ResearchError('signal_attempt_missing', 'A running signal step has no durable attempt')
        root = storage_root() / 'signal-studies' / step.id
        payload_path, result_path = root / 'payload.json', root / 'result.json'
        if result_path.exists() and payload_path.exists() and digest(payload_path) == step.input_manifest.get('payload_sha256'):
            with open_regular(payload_path) as stream: payload = json.load(stream)
            with open_regular(result_path) as stream: report = json.load(stream)
            if (report.get('attempt_id') == attempts[-1]['id'] and report.get('dataset_sha256') == payload['dataset_sha256'] and report.get('window') == payload['window']
                    and report.get('phase') == payload['phase']):
                finish(db, step, attempts[-1]['id'], value={
                    'summary': {key: value for key, value in report.items() if key != 'events'},
                    'evidence': {'path': str(result_path), 'sha256': digest(result_path),
                        'uri': f'quant://research-step/{step.id}/signals'}})
                continue
        attempts[-1]['status'] = 'uncertain'; _save_attempt(step, attempts)
        step.status, step.error_code, step.error_detail = 'blocked', 'signal_execution_uncertain', 'Previous execution was interrupted. Review and explicitly retry; no computation was replayed.'
        s.get(db, ResearchTopic, step.topic_id).status = 'waiting_user'


def retry(db, topic_id, step_id, key):
    from src.research.projects import human_only
    human_only()
    def action():
        topic = s.get(db, ResearchTopic, topic_id, lock=True)
        step = s.get(db, ResearchStep, step_id)
        plan = s.get(db, ResearchPlan, step.plan_id)
        if step.topic_id != topic.id or topic.current_plan_id != plan.id or step.executor_type != 'signal' or step.status != 'blocked' or topic.status == 'cancelled':
            raise s.ResearchError('signal_retry_not_allowed', 'Retry only a blocked current approved signal step')
        s.check_computation_budget(plan)
        attempts = _usage(step)
        if attempts and attempts[-1]['status'] == 'uncertain':
            if any(item['identity'].get('runtime_artifact_id') for item in plan.snapshot['definitions']):
                from src.research.artifact_runtime import docker_environment
                try:
                    current = subprocess.run(['docker', 'ps', '-q', '--filter', f'name=^/quant-signal-{step.id}$'],
                        capture_output=True, text=True, check=True, timeout=15, env=docker_environment())
                except (OSError, subprocess.SubprocessError) as exc:
                    raise s.ResearchError('signal_execution_uncertain', 'Docker could not reconcile the previous attempt') from exc
                if current.stdout.strip():
                    raise s.ResearchError('signal_execution_active', 'The previous container is still running; wait for it to finish')
            attempts[-1]['status'] = 'failed'
            attempts[-1]['prefix_calls'] = attempts[-1]['reserved_prefix_calls']
            attempts[-1]['statistic_cells'] = attempts[-1]['reserved_statistic_cells']
            _save_attempt(step, attempts)
        step.status, topic.status = 'ready', 'running'
        step.error_code = step.error_detail = None
        return {'step_id': step.id, 'status': step.status}
    return s.mutation(db, f'signal_retry:{topic_id}', key, {'step_id': step_id}, action)


async def run(stop):
    while not stop.is_set():
        try:
            claimed = await asyncio.to_thread(process_next, shutdown_check=stop.is_set)
        except Exception:
            logging.exception('Signal worker iteration failed'); claimed = False
        if not claimed:
            try:
                await asyncio.wait_for(stop.wait(), timeout=2)
            except TimeoutError:
                pass
