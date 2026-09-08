"""Short database transitions; quantitative jobs execute in the existing worker pool."""
from datetime import UTC, datetime
from sqlalchemy import select, func
from src.models.tables import ResearchTopic, ResearchPlan, ResearchStep, ResearchExperiment, ExperimentCandidate, ExperimentRound, Strategy
from src.research.schemas import PlanDraft
from src.research.service import get, TERMINAL, ResearchError, check_computation_budget
from src.research.executors import research_executor
from src.schemas.research import AdaptiveExperimentSpec, AdaptiveSearchPolicy, AdaptiveCandidateProposal
from src.services.adaptive_research_service import create_category_study
from src.services.strategy_registry import build_strategy_catalog


def start_step(db, topic, step):
    plan=get(db,ResearchPlan,step.plan_id)
    if not plan.approved_at or topic.current_plan_id!=plan.id:
        raise ResearchError("plan_not_approved","The current plan must be approved")
    check_computation_budget(plan)
    draft=PlanDraft.model_validate(plan.spec)
    frozen=plan.snapshot
    current=next(x for x in build_strategy_catalog() if x["strategy_type"]==draft.strategy_type)
    if current.get("algorithm_revision")!=frozen["strategy"]["algorithm_revision"]:
        raise ResearchError("algorithm_changed","Native algorithm changed after approval; create a new plan")
    if step.step_type=="holdout":
        first=db.scalar(select(ResearchStep).where(ResearchStep.plan_id==plan.id,ResearchStep.sequence==1))
        champion=db.scalar(select(ExperimentCandidate).where(ExperimentCandidate.experiment_id==first.experiment_id,
            ExperimentCandidate.pareto_rank==1).order_by(ExperimentCandidate.params_hash).limit(1))
        if champion is None: raise ResearchError("no_champion","No valid Pareto champion can be frozen")
        candidates=[AdaptiveCandidateProposal(overrides=champion.parameter_overrides,rationale="Quant frozen Pareto champion")]
        spec_window=draft.sealed_holdout
        sample_kinds=["out_of_sample"]
        policy=AdaptiveSearchPolicy(maxRounds=1,maxTrials=max(4,frozen["holdout_reserved"]),objectives=draft.search_policy.objectives)
        step.output_manifest={"champion_hash":champion.params_hash,"opened_at":datetime.now(UTC).isoformat()}
    else:
        candidates=draft.initial_candidates;spec_window=draft.out_of_sample
        sample_kinds=["in_sample","out_of_sample"]
        policy=draft.search_policy.model_copy(update={"max_trials":frozen["discovery_budget"]})
    strategy_id=frozen["strategy"]["id"]
    if strategy_id is None:
        # A concrete draft is required only when the plan started from a catalog category.
        strategy=Strategy(strategy_key=f"research:{plan.id}",name=draft.name,
            strategy_type=draft.strategy_type,params=frozen["strategy"]["params"],status="draft",version=1)
        existing=db.scalar(select(Strategy).where(Strategy.strategy_key==strategy.strategy_key))
        if existing: strategy=existing
        else: db.add(strategy);db.flush()
        strategy_id=str(strategy.id)
    spec=AdaptiveExperimentSpec(name=draft.name,hypothesis=draft.hypothesis,
        strategyId=strategy_id,strategyType=draft.strategy_type,
        basketId=draft.basket_id,universePolicy=draft.universe_policy,
        inSample=draft.in_sample,outOfSample=spec_window,sampleKinds=sample_kinds,
        costScenarios=draft.cost_scenarios,initialCash=draft.initial_cash,
        benchmarkSymbol=draft.benchmark_symbol,stopPolicy=draft.stop_policy,
        searchPolicy=policy,initialCandidates=candidates)
    e=create_category_study(db,research_topic_id=topic.id,spec=spec,
        idempotency_key=f"research-step:{step.id}",frozen=frozen,commit=False)
    e.run_manifest={**e.run_manifest,"policyStartedAt":plan.approved_at.isoformat()}
    step.experiment_id=e.id;step.status="running";step.started_at=datetime.now(UTC)


def tick(db):
    # Always lock topic before steps/tasks, matching HTTP/MCP mutation order.
    topics=list(db.scalars(select(ResearchTopic).where(ResearchTopic.status=="running")
        .order_by(ResearchTopic.created_at).with_for_update(skip_locked=True).limit(20)))
    for topic in topics:
        steps=list(db.scalars(select(ResearchStep).where(ResearchStep.topic_id==topic.id,
            ResearchStep.plan_id==topic.current_plan_id).order_by(ResearchStep.sequence)))
        for step in steps:
            if step.status=="ready":
                try:
                    with db.begin_nested(): start_step(db,topic,step)
                except (ResearchError,ValueError) as exc:
                    step.status="blocked";step.error_code=getattr(exc,"code","invalid_plan")
                    step.error_detail=str(exc)[:2000];topic.status="waiting_user"
                break
            if step.status!="running" or not step.experiment_id: continue
            e=get(db,ResearchExperiment,step.experiment_id)
            if e.status not in TERMINAL|{"waiting_ai"}: break
            ordinal=db.scalar(select(func.max(ExperimentRound.ordinal)).where(ExperimentRound.experiment_id==e.id)) or 0
            task=research_executor().prepare(topic_id=topic.id,step_id=step.id,
                task_type="final_review" if step.step_type=="holdout" or e.status in TERMINAL else "analyze",
                context={"experiment_id":str(e.id),"round":ordinal,"evidence_uri":f"quant://experiment/{e.id}/summary"})
            db.add(task);step.status="waiting_external";topic.status="waiting_ai"
            break
    db.flush()
    return len(topics)
