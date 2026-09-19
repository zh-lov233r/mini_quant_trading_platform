import type { DateWindow, CostScenario, ExperimentStopPolicy, PointInTimeUniversePolicy } from './research';
export type TopicStatus = 'draft' | 'planning' | 'running' | 'waiting_ai' | 'waiting_user' | 'completed' | 'cancelled';
export type ResearchPhase = 'planning' | 'approval' | 'experiment' | 'analysis' | 'completed' | 'cancelled' | 'blocked' | 'engineering' | 'revision';
export interface ResearchSource { type?: 'strategy' | 'backtest'; id?: string; name?: string; version?: number; available?: boolean; }
export interface ResearchTopic {
  project_id: string | null;
  creation_context: Record<string, unknown>;
  id: string; title: string; question: string; hypothesis: string | null; status: TopicStatus;
  current_plan_id: string | null; source: ResearchSource; created_at: string; updated_at: string; closed_at: string | null;
}
export interface TopicCreate {
  project_id?: string | null; question: string; title?: string; source_type?: 'strategy' | 'backtest'; source_id?: string; }
export interface ResearchBudget { limit: number; allocated: number; completed: number; failed: number; cancelled: number; holdout_reserved: number; remaining: number; deadline: string | null; expired: boolean; approved: boolean; }
export type ResearchAction = "copy_planning" | "review_plan" | "view_experiment" | "copy_analysis" | "view_evidence" | "resolve_blocker" | "review_engineering" | "request_revision";
export interface RoundProgress { round_id: string; ordinal: number; total: number; queued: number; running: number; completed: number; failed: number; cancelled: number; }
export interface AnalysisPage { is_final: boolean; task_id: string; topic_id: string; step_id: string | null; outcome: string | null; created_at: string; text: string; total: number; offset: number; next_offset: number | null; evidence_refs: string[]; unavailable_reason: string | null; }
export interface WorkspaceSummary {
  ai_state: string; needs_attention: boolean; progressing: boolean; round_progress: RoundProgress | null;
  next_action: ResearchAction;
  phase: ResearchPhase; source: ResearchSource; plan_revision: number | null; step_id: string | null; experiment_id: string | null; current_round: number;
  task: { id: string; version: number; type: string } | null; block_reason: string | null; budget: ResearchBudget;
}
export interface ResearchListItem extends ResearchTopic { summary: WorkspaceSummary; conclusion_preview: { text: string; created_at: string } | null; }
export interface ResearchPage { items: ResearchListItem[]; total: number; limit: number; offset: number; owner_topic: { id: string; title: string } | null; }
export interface ResearchPlan {
  id: string; topic_id: string; revision: number; approved_at: string | null; created_at: string;
  spec: {
name: string; hypothesis: string; strategy_type: string; strategy_id: string | null; strategy_overrides: Record<string, unknown>;
    basket_id: string | null; universe_policy: PointInTimeUniversePolicy | null; in_sample: DateWindow; out_of_sample: DateWindow; sealed_holdout: DateWindow | null;
    initial_cash: number; benchmark_symbol: string | null; cost_scenarios: CostScenario[];
    search_policy: { maxRounds: number; maxTrials: number; objectives: { metric: string; direction: string }[] };
    parameter_space: Record<string, (number | boolean | string)[]>; initial_candidates: { overrides: Record<string, unknown>; rationale?: string }[]; stop_policy: ExperimentStopPolicy;
};
  snapshot: {
strategy: { id: string | null; version: number; strategy_type: string; algorithm_revision: string | number; params: Record<string, unknown> };
    universe_summary: { membership_fingerprint?: string; symbols_preview?: string[]; symbol_count: number; basketName?: string; membershipSemantics?: string }; initial_trial_count: number; discovery_budget: number; holdout_reserved: number;
};
}
export interface PlanHistory { items: ResearchPlan[]; previous_approved: ResearchPlan | null; total: number; limit: number; offset: number; }
export interface ResearchStep { id: string; plan_id: string; sequence: number; step_type: string; executor_type: string; status: string; experiment_id: string | null; error_code: string | null; error_detail: string | null; started_at: string | null; completed_at: string | null; }
export interface TopicAITask {
id: string; step_id: string | null; task_type: string; executor_type: string; status: string; version: number; created_at: string; completed_at: string | null;
  result: { analysis?: string; outcome?: string; analysis_truncated?: boolean; unavailable_reason?: string | null } | null; error: { error_code: string; message: string } | null;
}
export interface ResearchEvidence { uri: string; kind: 'experiment' | 'backtest' | 'strategy'; id: string; available: boolean; name: string; status: string; start_date: string | null; end_date: string | null; sample_size: number | null; metrics: Record<string, number | null>; }
export interface TopicDetail {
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
