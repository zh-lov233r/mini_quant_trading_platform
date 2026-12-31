import type { DateWindow, CostScenario, ExperimentStopPolicy, PointInTimeUniversePolicy, FixedMatrixSelectionPolicy, FixedMatrixSelection } from './research';
import type {BacktestPersistLevel} from './backtest';
import type {EventRiskPolicy} from './event-risk';
export type ResearchKind = 'new_strategy' | 'improve_strategy' | 'diagnosis' | 'signal_effectiveness' | 'strategy_comparison';
export type TopicStatus = 'draft' | 'planning' | 'running' | 'waiting_ai' | 'waiting_user' | 'completed' | 'cancelled';
export type ResearchPhase = 'planning' | 'approval' | 'experiment' | 'analysis' | 'completed' | 'cancelled' | 'blocked' | 'engineering' | 'revision';
export interface ResearchSource { type?: 'strategy' | 'backtest'; id?: string; name?: string; version?: number; available?: boolean; }
export interface ResearchTopic {
  research_kind: ResearchKind;
  baseline_strategy_id: string | null;
  baseline_snapshot: Record<string, unknown> | null;
  project_id: string;
  creation_context: Record<string, unknown>;
  id: string; title: string; question: string; hypothesis: string | null; status: TopicStatus;
  current_plan_id: string | null; source: ResearchSource; created_at: string; updated_at: string; closed_at: string | null;
}
export interface TopicCreate {
  research_kind: ResearchKind; baseline_strategy_id?: string | null;
  project_id: string; question: string; title?: string; source_type?: 'strategy' | 'backtest'; source_id?: string; }
export interface ResearchBudget { unit?:'backtests'|'prefix_calls'; limit: number; allocated: number; completed: number; failed: number; cancelled: number; holdout_reserved: number; verification_reserved?: number; remaining: number; deadline: string | null; expired: boolean; approved: boolean; }
export type ResearchAction = "copy_planning" | "review_plan" | "view_experiment" | "copy_analysis" | "view_evidence" | "resolve_blocker" | "review_engineering" | "request_revision" | "resume_ai" | "reconcile_ai" | "view_progress" | "review_candidates" | "view_outcomes" | "view_conclusion";
export interface RoundProgress { round_id: string; ordinal: number; total: number; queued: number; running: number; completed: number; failed: number; cancelled: number; }
export interface AnalysisPage { is_final: boolean; task_id: string; topic_id: string; step_id: string | null; outcome: string | null; created_at: string; text: string; total: number; offset: number; next_offset: number | null; evidence_refs: string[]; unavailable_reason: string | null; }
export interface ResearchGuide {
  stage: 'planning' | 'approval' | 'execution' | 'conclusion' | 'adoption';
  notice: 'service_offline' | 'needs_input' | 'cancelled' | 'concluded' | 'pending_integration' | 'adopted' | 'verifying' | 'ready_to_adopt' | 'verification_failed' | 'review_candidates' | 'awaiting_approval' | 'executing' | 'uncertain' | 'failed' | 'analyzing' | 'engineering_required' | 'revision' | 'paused' | 'needs_configuration' | 'ai_working';
  primary_action: ResearchAction;
  primary_target: 'discussion' | 'plan' | 'engineering' | 'progress' | 'conclusion';
  engineering: {id: string; status: string; revision: number; error_message: string | null} | null;
  candidates: {id: string; experiment_id: string; status: CandidateAdoption['status']}[];
  candidate_count: number;
  outcomes: {total: number; pending_integration: number; integrated: number};
}
export interface CumulativeResearchBudget {allocated:number;completed:number;failed:number;cancelled:number;plan_count:number;}
export interface ResearchPreflight {market?:"US"|"CN"|null;status:"ready"|"warn"|"blocked";checked_at:string;checks:{code:string;status:"ready"|"warn"|"blocked";message:string;details:Record<string,unknown>}[];latest_observed_date:string|null;latest_research_ready_date:string|null;scope_fingerprint:string;}
export interface ResearchExecutionProtocol {candidate_selection:"pareto_rank_then_params_hash"|'oos_cost_robustness';objectives:{metric:string;direction:string}[];metric_basis:string;}
export type CreationOrigin = 'codex' | 'platform' | 'direct';
export interface WorkspaceSummary {
  creation_origin: CreationOrigin;
  cumulative_budget:CumulativeResearchBudget;
  guide: ResearchGuide;
  ai_state: string; needs_attention: boolean; progressing: boolean; round_progress: RoundProgress | null;
  next_action: ResearchAction;
  phase: ResearchPhase; source: ResearchSource; plan_revision: number | null; step_id: string | null; experiment_id: string | null; current_round: number;
  task: { id: string; version: number; type: string } | null; block_reason: string | null; budget: ResearchBudget;
}
export interface ResearchListItem extends ResearchTopic { summary: WorkspaceSummary; conclusion_preview: { text: string; created_at: string } | null; }
export interface ResearchPage { items: ResearchListItem[]; total: number; limit: number; offset: number; owner_topic: { id: string; title: string } | null; }
export type BatchSearch = {mode:'exact'; backend?:'auto'|'cpu'|'verify'} | {mode:'gpu'; top_k:number; rerank_factor?:number; min_events:number; max_prefix_calls:number};
export interface ScreenPage {
  total:number; next_offset:number|null; items:{params_hash:string; score:number|null; events:number; training_return:number|null; training_fills:number|null;
    training_drawdown:number|null; window_returns:number[]|null; quality_score:number|null; exploration_score:number|null;
    rolling_adjustment:number|null; model_adjustment:number|null; model_through:number|null;
    market_regime:'up_normal'|'up_high'|'range_normal'|'range_high'|'down_normal'|'down_high'|null;
    model_confidence:number|null; neighbor_count:number|null; neighbor_dispersion:number|null; neighbor_adjustment:number|null;
    top_k_probability:number|null; unique_first_probability:number|null; coverage_penalty:number|null;
    selected_window:number|null; selected_by:'event'|'return'|'diversity'|'quality'|'exploration'|'window'|'rolling'|'model'|null; selected:boolean}[];
}
export interface AdaptiveResearchPlan {
  auto_verification_status?: string|null;
  id: string; topic_id: string; revision: number; approved_at: string | null; created_at: string;
  spec: {
kind?: 'adaptive_backtest'; name: string; hypothesis: string; strategy_type: string; strategy_id: string | null; strategy_overrides: Record<string, unknown>;
    batch_search?:BatchSearch|null;
    persist_level?: BacktestPersistLevel;
    event_risk?: EventRiskPolicy | null;
    runtime_artifact_id?: string | null;
    basket_id: string | null; universe_policy: PointInTimeUniversePolicy | null; in_sample: DateWindow; out_of_sample: DateWindow; sealed_holdout: DateWindow | null;
    initial_cash: number; benchmark_symbol: string | null; cost_scenarios: CostScenario[];
    search_policy: { maxRounds: number; maxTrials: number; objectives: { metric: string; direction: string }[] };
    parameter_space: Record<string, (number | boolean | string)[]>; initial_candidates: { overrides: Record<string, unknown>; rationale?: string }[]; stop_policy: ExperimentStopPolicy;
    selection_policy?: FixedMatrixSelectionPolicy | null;
};
  snapshot: {
    batch_search?:{mode:'exact'|'gpu';total:number;valid:number;duplicates:number;invalid:number;formal:number;digest:string}|null;
    auto_verify?: boolean;
    knowledge_extraction?:{enabled:boolean};
    preflight?:ResearchPreflight;execution_protocol?:ResearchExecutionProtocol;
strategy: { id: string | null; version: number; strategy_type: string; algorithm_revision: string | number; params: Record<string, unknown> };
    universe_summary: { membership_fingerprint?: string; symbols_preview?: string[]; symbol_count: number; basketName?: string; membershipSemantics?: string }; initial_trial_count: number; discovery_budget: number; holdout_reserved: number; verification_reserved?: number;
};
}
export interface ComparisonMember {key:string;name:string;strategy_type:string;strategy_id?:string|null;strategy_overrides:Record<string,unknown>;}
export interface ComparisonPlanSpec {kind:'strategy_comparison';name:string;hypothesis:string;members:ComparisonMember[];basket_id:string|null;universe_policy:PointInTimeUniversePolicy|null;in_sample:DateWindow;out_of_sample:DateWindow;cost_scenarios:CostScenario[];initial_cash:number;benchmark_symbol:string|null;max_backtests:number;stop_policy:ExperimentStopPolicy;reference_key:string;}
export interface SignalDefinition {key:string;name:string;strategy_id?:string|null;runtime_artifact_id?:string|null;strategy_type?:string|null;params:Record<string,unknown>;}
export interface SignalPlanSpec {kind:'signal_effectiveness';name:string;hypothesis:string;definitions:SignalDefinition[];basket_id:string|null;universe_policy:PointInTimeUniversePolicy|null;window:DateWindow;sealed_holdout:DateWindow|null;benchmark_symbol:string;directions:string[];horizons:number[];primary_horizon:number;statistics:{method?:string;correction?:string;seed:number;replicates:number;block_length:number;alpha:number};budget:{max_prefix_calls:number;max_events:number;max_duration_seconds:number;max_statistic_cells:number};}
export interface FrozenStudyMember {key:string;name:string;id:string|null;version:number|null;strategy_type:string;params:Record<string,unknown>;params_hash:string;algorithm_revision:string|number;history_length:number;required_features?:string[];}
export interface FrozenSignalDefinition {key:string;name:string;runtime:{strategy_type:string;params:Record<string,unknown>};identity:{strategy_id?:string|null;strategy_key?:string|null;version?:number|null;algorithm_revision?:string|number;runtime_artifact_id?:string;artifact_sha256?:string;build_id?:string;abi_version?:string|number;kernel_version?:string;pending_engineering?:boolean};required_features:string[];history_length:number;params_hash:string;}
interface StudyResearchPlan {id:string;topic_id:string;revision:number;approved_at:string|null;created_at:string;spec:ComparisonPlanSpec|SignalPlanSpec;snapshot:{knowledge_extraction?:{enabled:boolean};members?:FrozenStudyMember[];definitions?:FrozenSignalDefinition[];universe_summary:AdaptiveResearchPlan['snapshot']['universe_summary'];[key:string]:unknown};}
export type ResearchPlan = AdaptiveResearchPlan|StudyResearchPlan;
export function isAdaptiveResearchPlan(plan:ResearchPlan):plan is AdaptiveResearchPlan{return !plan.spec.kind||plan.spec.kind==='adaptive_backtest';}
export interface ComparisonStudySample {sample_kind:string;cost_scenario:string;start_date:string;end_date:string;status:string;run_id:string|null;metrics:Record<string,number|null>;delta:Record<string,number|null>;error:string|null;}
export interface ComparisonStudyResult {kind:'strategy_comparison';reference_key:string;conditions:{in_sample:DateWindow;out_of_sample:DateWindow;cost_scenarios:CostScenario[];initial_cash:number;benchmark_symbol:string|null};data_fingerprint:string;members:{member:Omit<FrozenStudyMember,'params'>;experiment_id:string;status:string;samples:ComparisonStudySample[]}[];evidence_refs:string[];}
export interface SignalStudyStatistic {all_events?:{count:number;mean:number|null;median:number|null;positive_fraction:number|null};key:string;definition_key:string;direction:string;horizon:number;primary:boolean;event_bearing_blocks:number;count:number;mean:number|null;lower95:number|null;upper95:number|null;p_value:number|null;adjusted_p_value:number|null;rejected:boolean|null;inference_status:string;effect_direction?:'positive'|'negative'|'zero'|'unavailable';reasons:string[];}
export interface SignalStudyResult {summary:{kind:'signal_effectiveness';phase:'exploratory'|'confirmation';window:DateWindow;dataset_sha256:string;definitions:(Pick<FrozenSignalDefinition,'key'|'name'|'identity'|'params_hash'>&{strategy_type:string})[];funnel:Record<string,number>;definition_funnels:Record<string,Record<string,number>>;statistics:{hypotheses:SignalStudyStatistic[];calendar_sessions:number;statistic_cells:number};usage:{prefix_calls:number;events:number;statistic_cells:number;elapsed_seconds:number}};evidence:{uri:string;sha256:string};}
export type ResearchStudy = {kind:'strategy_comparison';step_id:string;status:string;uri:string;available:boolean;result:ComparisonStudyResult|null;error:string|null}|{kind:'signal_effectiveness';step_id:string;status:string;uri:string;available:boolean;result:SignalStudyResult|null;error:string|null};
export interface PlanHistory { items: ResearchPlan[]; previous_approved: ResearchPlan | null; total: number; limit: number; offset: number; }
export interface ResearchStep { screen_processed?:number|null;screen_device?:string|null;screen_selected?:number|null; id: string; plan_id: string; sequence: number; step_type: string; executor_type: string; status: string; experiment_id: string | null; error_code: string | null; error_detail: string | null; started_at: string | null; completed_at: string | null; selection?: FixedMatrixSelection | null; selection_unavailable_reason?: string | null; }
export interface TopicAITask {
id: string; step_id: string | null; task_type: string; executor_type: string; status: string; version: number; created_at: string; completed_at: string | null;
  result: { analysis?: string; outcome?: string; analysis_truncated?: boolean; unavailable_reason?: string | null } | null; error: { error_code: string; message: string } | null;
}
export interface ResearchEvidence { uri: string; kind: 'experiment' | 'backtest' | 'strategy' | 'study'; id: string; available: boolean; name: string; status: string; start_date: string | null; end_date: string | null; sample_size: number | null; metrics: Record<string, number | null>; }
export interface TopicState {
  topic: Omit<ResearchTopic, 'baseline_snapshot' | 'creation_context'> & { current_project_id: string | null; codex_promoted: boolean };
  source: ResearchSource;
  summary: WorkspaceSummary;
  cumulative_budget: CumulativeResearchBudget;
  intake: {project_id:string;draft_id:string} | null;
  plan: Pick<ResearchPlan, 'id' | 'revision' | 'approved_at'> | null;
  steps: ResearchStep[];
}
export interface ResearchPanel extends Pick<TopicDetail, 'steps' | 'experiments' | 'evidence' | 'events' | 'activity' | 'ai_tasks' | 'latest_analysis' | 'conclusion' | 'conclusion_unavailable_reason'> {
  panel: 'overview' | 'evidence' | 'activity' | 'conclusion';
  topic: ResearchTopic | null;
  studies: ResearchStudy[];
  offset: number; limit: number; total: number;
  text_offset: number; text_total: number; next_text_offset: number | null;
}

export interface TopicDetail {
  cumulative_budget:CumulativeResearchBudget;
  studies?:ResearchStudy[];
  intake:{project_id:string;draft_id:string}|null;
  latest_analysis: AnalysisPage | null;
  conclusion_unavailable_reason: string | null;
  events: { id: string; kind: string; at: string; revision: number | null; round: number | null; status: string | null }[];
  topic: ResearchTopic; source: ResearchSource; summary: WorkspaceSummary; plan: ResearchPlan | null; steps: ResearchStep[]; ai_tasks: TopicAITask[];
  activity: { id: string; tool: string; result_status: string; error_code: string | null; created_at: string }[];
  experiments: { id: string; status: string; progress: Record<string, string | number | null> }[]; evidence: ResearchEvidence[];
  conclusion: { text: string; evidence_refs: string[]; created_at: string } | null;
}

export interface ExperimentWorkspace {
  id: string; name: string; status: string; topic_id: string; topic_title: string; project_id: string | null; project_name: string | null;
  plan_id: string | null; plan_revision: number | null; is_current_plan: boolean; summary: WorkspaceSummary; round_progress: RoundProgress | null;
  analysis: AnalysisPage | null; next_steps: {id: string; type: string; status: string; experiment_id: string | null}[];
  events: {round: number; status: string; at: string | null}[];
  error_code: string | null; error_message: string | null; updated_at: string | null;
}

export interface CandidateAdoption {
  candidate_id: string;
  outcome_id: string | null;
  status: 'not_verified' | 'queued' | 'running' | 'failed' | 'verified' | 'adopted' | 'adopted_pending_integration';
  verification_run_id: string | null;
  strategy_id: string | null;
  error: string | null;
}

export interface ResearchOutcome {id:string;topic_id:string;candidate_id:string;runtime_artifact_id:string|null;strategy_id:string|null;status:"pending_integration"|"integrated";rules:Record<string,unknown>;review:Record<string,unknown>;evidence_refs:string[];decision:string|null;created_at:string;decided_at:string|null;}

export interface SignalEventPage {offset:number;limit:number;total:number;next_offset:number|null;sha256:string;summary:{statistics:SignalStudyResult['summary']['statistics']}&Record<string,unknown>;items:{definition_key:string;instrument_id:number;symbol:string;origin_date:string;observed_at:string;direction:string;event_type:string;event_kind:string;included:boolean;labels:Record<string,{status:string;excess:number|null}>}[];}
