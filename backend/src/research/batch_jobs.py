"""One GPU consumer under the research worker's exclusive database lease."""
import asyncio
import logging
from sqlalchemy import select

from src.core.db import SessionLocal
from src.models.tables import ResearchTopic, ResearchPlan, ResearchStep
from src.research import service, batch_search
from src.research.preflight import check_plan, require_ready
from src.research.schemas import PlanDraft


def update(step_id, *, processed=None, partial=None, evidence=None, error=None):
    with SessionLocal() as db:
        step = db.get(ResearchStep, step_id)
        topic = service.get(db, ResearchTopic, step.topic_id, lock=True)
        if topic.status != "running" or topic.current_plan_id != step.plan_id or step.status != "ready":
            raise service.ResearchError("search_stopped", "Search is no longer active")
        if error:
            step.status, topic.status = "blocked", "waiting_user"
            step.error_code, step.error_detail = error
        else:
            step.output_manifest = {**step.output_manifest, "processed": processed}
            if partial:
                step.output_manifest = {**step.output_manifest, "screen_partial": partial}
            if evidence:
                step.output_manifest = {**step.output_manifest, "screen": evidence}
                step.output_manifest.pop("screen_partial", None)
        db.commit()


def run_once(stop):
    with SessionLocal() as db:
        item = db.execute(select(ResearchPlan, ResearchStep).join(ResearchStep, ResearchStep.plan_id==ResearchPlan.id)
            .join(ResearchTopic, ResearchTopic.current_plan_id==ResearchPlan.id)
            .where(ResearchTopic.status=="running", ResearchStep.status=="ready", ResearchStep.sequence==1,
                ResearchPlan.approved_at.is_not(None), ResearchPlan.spec["batch_search"]["mode"].as_string()=="gpu",
                ResearchStep.output_manifest["screen"].is_(None))
            .order_by(ResearchPlan.approved_at).limit(1)).first()
        if not item:
            return
        plan, step = item
        step_id = step.id

        def check(processed=None):
            if stop.is_set():
                raise service.ResearchError("search_stopped", "Worker is stopping")
            service.check_computation_budget(plan)
            if processed is not None:
                update(step_id, processed=processed)
            elif db.scalar(select(ResearchTopic.status).where(ResearchTopic.id==step.topic_id,
                    ResearchTopic.current_plan_id==plan.id)) != "running":
                raise service.ResearchError("search_stopped", "Search is no longer active")

        try:
            check()
            draft = PlanDraft.model_validate(plan.spec)
            preflight = check_plan(db, draft, plan.snapshot)
            require_ready(preflight)
            if preflight["scope_fingerprint"] != plan.snapshot["preflight"]["scope_fingerprint"]:
                raise service.ResearchError("research_inputs_changed", "Approved inputs changed")
            evidence = batch_search.screen(db, draft, plan.snapshot, check,
                partial=step.output_manifest.get("screen_partial"),
                save=lambda count, partial: update(step_id, processed=count, partial=partial))
            check()
            update(step_id, processed=evidence["processed"], evidence=evidence)
        except service.ResearchError as exc:
            if exc.code != "search_stopped":
                update(step_id, error=(exc.code, str(exc)[:500]))
        except (ImportError, OSError, RuntimeError, ValueError, MemoryError, KeyError) as exc:
            logging.exception("Batch search stopped")
            update(step_id, error=("screen_failed", type(exc).__name__ + ": " + str(exc)[:300]))


async def run(stop):
    while not stop.is_set():
        try:
            await asyncio.to_thread(run_once, stop)
        except service.ResearchError as exc:
            if exc.code != "search_stopped":
                raise
        except Exception:
            logging.exception("GPU worker iteration failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=2)
        except TimeoutError:
            continue
