"""Short database transitions; quantitative jobs execute in the existing worker pool."""
from datetime import UTC, datetime
from sqlalchemy import select, func
from src.models.tables import ResearchTopic, ResearchPlan, ResearchStep, ResearchExperiment, ExperimentCandidate, ExperimentRound, Strategy
from src.research.schemas import PlanDraft
from src.research.service import (get, TERMINAL, ResearchError, check_computation_budget,
    complete_research_step, queue_final_review)
from src.research.executors import research_executor
from src.research.budgets import plan_budget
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
    budget=plan_budget(db,plan)
    required=frozen['holdout_reserved'] if step.step_type=='holdout' else frozen['initial_trial_count']
    available=budget['remaining'] + (budget['holdout_reserved'] if step.step_type=='holdout' else 0)
    if required>available:
        raise ResearchError('budget_exceeded','The approved budget cannot cover this research step')
    if draft.runtime_artifact_id:
        from src.research.artifact_runtime import artifact_catalog
        current = artifact_catalog(db, draft.runtime_artifact_id, topic_id=topic.id)
    else:
        current=next(x for x in build_strategy_catalog() if x["strategy_type"]==draft.strategy_type)
    if current.get("algorithm_revision")!=frozen["strategy"]["algorithm_revision"]:
        raise ResearchError("algorithm_changed","Native algorithm changed after approval; create a new plan")
    from src.research.preflight import check_plan, require_ready
    preflight = check_plan(db, draft, frozen)
    require_ready(preflight)
    if not frozen.get('preflight') or preflight['scope_fingerprint'] != frozen['preflight']['scope_fingerprint']:
        raise ResearchError('research_inputs_changed', 'Research inputs changed after approval; save and approve a new snapshot')
    if step.step_type=="holdout":
        first=db.scalar(select(ResearchStep).where(ResearchStep.plan_id==plan.id,ResearchStep.sequence==1))
        if draft.selection_policy:
            from src.research.selection import frozen_candidate
            champion = frozen_candidate(db, plan, first)
        else:
            champion=db.scalar(select(ExperimentCandidate).where(ExperimentCandidate.experiment_id==first.experiment_id,
                ExperimentCandidate.is_baseline.is_(False), ExperimentCandidate.pareto_rank.is_not(None))
                .order_by(ExperimentCandidate.pareto_rank, ExperimentCandidate.params_hash).limit(1))
        if champion is None: raise ResearchError("no_champion","No valid Pareto champion can be frozen")
        step.output_manifest={**(step.output_manifest or {}), "champion_hash":champion.params_hash,
            "champion_params":champion.params,"pareto_rank":champion.pareto_rank,
            "objective_values":{item.metric:champion.aggregate_metrics[item.metric] for item in draft.search_policy.objectives},
            "source_candidate_id":str(champion.id),"opened_at":datetime.now(UTC).isoformat()}
        db.flush()
        preflight = check_plan(db, draft, frozen, holdout=True)
        require_ready(preflight)
        candidates=[AdaptiveCandidateProposal(overrides=champion.parameter_overrides,rationale="Quant frozen Pareto champion")]
        spec_window=draft.sealed_holdout
        sample_kinds=["out_of_sample"]
        policy=AdaptiveSearchPolicy(maxRounds=1,maxTrials=max(4,frozen["holdout_reserved"]),objectives=draft.search_policy.objectives)
    else:
        candidates=draft.initial_candidates;spec_window=draft.out_of_sample
        sample_kinds=["in_sample","out_of_sample"]
        policy=draft.search_policy.model_copy(update={"max_trials":frozen["discovery_budget"]})
    strategy_id=frozen["strategy"]["id"]
    if strategy_id is None and not draft.runtime_artifact_id:
        # A concrete draft is required only when the plan started from a catalog category.
        strategy=Strategy(strategy_key=f"research:{plan.id}",name=draft.name,
            strategy_type=draft.strategy_type,params=frozen["strategy"]["params"],status="draft",version=1,
            algorithm_revision=frozen['strategy']['algorithm_revision'])
        existing=db.scalar(select(Strategy).where(Strategy.strategy_key==strategy.strategy_key))
        if existing: strategy=existing
        else: db.add(strategy);db.flush()
        strategy_id=str(strategy.id)
    spec=AdaptiveExperimentSpec(name=draft.name,hypothesis=draft.hypothesis,
        strategyId=strategy_id,strategyType=draft.strategy_type,
        runtimeArtifactId=draft.runtime_artifact_id,
        basketId=draft.basket_id,universePolicy=draft.universe_policy,
        inSample=draft.in_sample,outOfSample=spec_window,sampleKinds=sample_kinds,
        costScenarios=draft.cost_scenarios,initialCash=draft.initial_cash,
        benchmarkSymbol=draft.benchmark_symbol,stopPolicy=draft.stop_policy,
        persistLevel='full' if step.step_type == 'holdout' and not draft.runtime_artifact_id else draft.persist_level,
        eventRisk=draft.event_risk,
        searchPolicy=policy,initialCandidates=candidates)
    e=create_category_study(db,research_topic_id=topic.id,spec=spec,
        idempotency_key=f"research-step:{step.id}",frozen=frozen,commit=False)
    e.run_manifest={**e.run_manifest,"policyStartedAt":plan.snapshot.get('execution_started_at') or plan.approved_at.isoformat(),
        'dataSnapshotRequired': True, 'approved_input_fingerprint': preflight['scope_fingerprint']}
    if draft.event_risk:
        e.run_manifest = {**e.run_manifest, 'eventRiskContext': preflight['event_risk_context']}
    benchmark = next((item['details'] for item in preflight['checks'] if item['code']=='benchmark'), None)
    if benchmark:
        e.run_manifest = {**e.run_manifest, 'benchmark': {key: benchmark[key] for key in ('symbol', 'instrument_id')}}
    step.experiment_id=e.id;step.status="running";step.started_at=datetime.now(UTC)


def tick(db):
    # Always lock topic before steps/tasks, matching HTTP/MCP mutation order.
    topics=list(db.scalars(select(ResearchTopic).where(ResearchTopic.status=="running")
        .order_by(ResearchTopic.created_at).with_for_update(skip_locked=True).limit(20)))
    for topic in topics:
        steps=list(db.scalars(select(ResearchStep).where(ResearchStep.topic_id==topic.id,
            ResearchStep.plan_id==topic.current_plan_id).order_by(ResearchStep.sequence)))
        plan = get(db, ResearchPlan, topic.current_plan_id)
        stopped = next((step for step in steps if step.experiment_id and
            (get(db, ResearchExperiment, step.experiment_id).run_manifest or {}).get("technical_failure")), None)
        if stopped:
            failure = get(db, ResearchExperiment, stopped.experiment_id).run_manifest["technical_failure"]
            stopped.status, stopped.error_code, stopped.error_detail = "blocked", failure["error_code"], failure["message"]
            topic.status = "waiting_user"
            continue
        if plan.spec.get('kind') == 'signal_effectiveness':
            # The durable signal worker owns computation; the controller only queues analysis.
            step = next((item for item in steps if item.status == 'running' and (item.output_manifest or {}).get('study_result')), None)
            if step:
                task = research_executor().prepare(topic_id=topic.id, step_id=step.id, task_type='final_review',
                    context={'evidence_uri': f'quant://study/{step.id}/summary'})
                db.add(task); step.status = 'waiting_external'; topic.status = 'waiting_ai'
            continue
        if plan.spec.get('kind') == 'strategy_comparison':
            from src.research import comparison
            try:
                with db.begin_nested():
                    for step in steps:
                        if step.status == 'ready':
                            comparison.start_member(db, topic, plan, step)
                    experiments = [get(db, ResearchExperiment, item.experiment_id) for item in steps if item.experiment_id]
                    if len(experiments) == len(steps) and all(item.status in TERMINAL for item in experiments):
                        saved = comparison.result(db, plan, steps)
                        for step in steps:
                            step.status, step.completed_at = 'completed', datetime.now(UTC)
                        last = steps[-1]
                        last.output_manifest = {**last.output_manifest, 'study_result': saved}
                        db.add(research_executor().prepare(topic_id=topic.id, step_id=last.id, task_type='final_review',
                            context={'evidence_uri': f'quant://study/{last.id}/summary'}))
                        last.status, topic.status = 'waiting_external', 'waiting_ai'
            except (ResearchError, ValueError) as exc:
                blocked = next((item for item in steps if item.status != 'completed'), steps[-1])
                blocked.status, blocked.error_code, blocked.error_detail = 'blocked', getattr(exc, 'code', 'invalid_plan'), str(exc)[:2000]
                topic.status = 'waiting_user'
            continue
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
            if plan.spec.get('selection_policy') and e.status in TERMINAL:
                try:
                    with db.begin_nested():
                        stop_reason = None
                        if step.step_type != 'holdout':
                            from src.research.selection import select_candidate
                            selected = select_candidate(db, plan, step)
                            step.output_manifest = {**(step.output_manifest or {}), 'selection': selected}
                            if selected['status'] != 'qualified':
                                stop_reason = selected['status']
                        if complete_research_step(db, topic, plan, step, stop_reason=stop_reason):
                            queue_final_review(db, topic, step)
                except ResearchError as exc:
                    step.status, step.error_code, step.error_detail = 'blocked', exc.code, str(exc)
                    topic.status = 'waiting_user'
                break
            ordinal=db.scalar(select(func.max(ExperimentRound.ordinal)).where(ExperimentRound.experiment_id==e.id)) or 0
            task=research_executor().prepare(topic_id=topic.id,step_id=step.id,
                task_type="final_review" if step.step_type=="holdout" or e.status in TERMINAL else "analyze",
                context={"experiment_id":str(e.id),"round":ordinal,"evidence_uri":f"quant://experiment/{e.id}/summary"})
            db.add(task);step.status="waiting_external";topic.status="waiting_ai"
            break
    db.flush()
    return len(topics)
