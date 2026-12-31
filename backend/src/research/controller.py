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
    batch = None
    if step.step_type=="holdout":
        first=db.scalar(select(ResearchStep).where(ResearchStep.plan_id==plan.id,ResearchStep.sequence==1))
        if draft.selection_policy:
            from src.research.selection import frozen_candidate
            champion = frozen_candidate(db, plan, first)
        else:
            from src.services.exploration_screening import eligible_champion
            champion = eligible_champion(db, get(db, ResearchExperiment, first.experiment_id))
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
        if draft.batch_search:
            from src.research.batch_search import proposals
            batch = proposals(db, draft, frozen, step.output_manifest.get("screen"))
            candidates = batch[:1]
        sample_kinds=["in_sample","out_of_sample"]
        policy=draft.search_policy.model_copy(update={"max_trials":frozen["discovery_budget"]})
    strategy_id=frozen["strategy"]["id"]
    if strategy_id is None and not draft.runtime_artifact_id:
        # A concrete draft is required only when the plan started from a catalog category.
        strategy=Strategy(strategy_key=f"research:{plan.id}",name=draft.name,is_current=False,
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
        idempotency_key=f"research-step:{step.id}",frozen=frozen,commit=False,batch_proposals=batch)
    e.run_manifest={**e.run_manifest,"policyStartedAt":plan.snapshot.get('execution_started_at') or plan.approved_at.isoformat(),
        'dataSnapshotRequired': True, 'approved_input_fingerprint': preflight['scope_fingerprint'],
        'selection_policy': plan.spec.get('selection_policy') if step.step_type != 'holdout' else None}
    if draft.batch_search and draft.batch_search.mode == "exact":
        e.run_manifest = {**e.run_manifest, "exact_backend": draft.batch_search.backend,
                          "exact_binary": frozen["batch_search"]["binary_sha256"],
                          "exact_cuda": frozen["batch_search"].get("cuda_sha256")}
    if draft.event_risk:
        e.run_manifest = {**e.run_manifest, 'eventRiskContext': preflight['event_risk_context']}
    benchmark = next((item['details'] for item in preflight['checks'] if item['code']=='benchmark'), None)
    if benchmark:
        e.run_manifest = {**e.run_manifest, 'benchmark': {key: benchmark[key] for key in ('symbol', 'instrument_id')}}
    step.experiment_id=e.id;step.status="running";step.started_at=datetime.now(UTC)


def tick(db):
    # Always lock topic before steps/tasks, matching HTTP/MCP mutation order.
    from src.research.adoption import approved_verification
    pending = db.execute(select(ResearchTopic, ResearchPlan, ResearchStep)
        .join(ResearchPlan, ResearchPlan.id == ResearchTopic.current_plan_id)
        .join(ResearchStep, ResearchStep.plan_id == ResearchPlan.id)
        .where(ResearchTopic.status == 'completed',
               ResearchStep.output_manifest['auto_verification'].as_string() == 'pending')
        .order_by(ResearchTopic.closed_at, ResearchTopic.id)
        .with_for_update(of=ResearchTopic, skip_locked=True).limit(20)).all()
    for topic, plan, step in pending:
        try:
            with db.begin_nested():
                outcome = approved_verification(db, topic, plan)
        except ValueError as exc:
            outcome = getattr(exc, 'code', 'verification_blocked')
        step.output_manifest = {**step.output_manifest, 'auto_verification': outcome}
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
                if (step.sequence == 1 and (plan.spec.get("batch_search") or {}).get("mode") == "gpu"
                        and not (step.output_manifest or {}).get("screen")):
                    break
                try:
                    with db.begin_nested(): start_step(db,topic,step)
                except (ResearchError,ValueError) as exc:
                    step.status="blocked";step.error_code=getattr(exc,"code","invalid_plan")
                    step.error_detail=str(exc)[:2000];topic.status="waiting_user"
                break
            if step.status!="running" or not step.experiment_id: continue
            e=get(db,ResearchExperiment,step.experiment_id)
            if e.status not in TERMINAL|{"waiting_ai"}: break
            if plan.spec.get("batch_search") and e.status in {"partially_failed", "failed", "cancelled"}:
                step.status, topic.status = "blocked", "waiting_user"
                step.error_code, step.error_detail = "batch_incomplete", "Incomplete evaluation. No winner published."
                break
            if plan.spec.get('selection_policy') and e.status in TERMINAL:
                try:
                    with db.begin_nested():
                        stop_reason = None
                        if step.step_type != 'holdout':
                            from src.research.selection import select_candidate
                            selected = select_candidate(db, plan, step)
                            step.output_manifest = {**(step.output_manifest or {}), 'selection': selected}
                            from src.services.exploration_screening import synchronize
                            candidates = list(db.scalars(select(ExperimentCandidate).where(
                                ExperimentCandidate.experiment_id == e.id)))
                            synchronize(db, e, candidates, selection=selected)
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
    return len(topics) + len(pending)
