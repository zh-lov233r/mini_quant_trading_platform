import type { DateWindow, CostScenario } from "./research";
export type TopicStatus = "draft" | "planning" | "running" | "waiting_ai" | "waiting_user" | "completed" | "cancelled";
export interface ResearchSource {
  type?: "strategy" | "backtest"; id?: string; version?: number; available?: boolean;
}
export interface ResearchTopic {
  id: string; title: string; question: string; hypothesis: string | null; status: TopicStatus;
  current_plan_id: string | null; source: ResearchSource;
  created_at: string; updated_at: string; closed_at: string | null;
}
export interface TopicCreate {
  question: string; title?: string; source_type?: "strategy" | "backtest"; source_id?: string;
}
export interface ResearchPlan {
  id: string; topic_id: string; revision: number; approved_at: string | null; created_at: string;
  spec: {
    name: string; hypothesis: string; strategy_type: string; strategy_id: string | null;
    in_sample: DateWindow; out_of_sample: DateWindow; sealed_holdout: DateWindow | null;
    initial_cash: number; cost_scenarios: CostScenario[];
    search_policy: { maxRounds: number; maxTrials: number; objectives: {metric: string; direction: string}[] };
    parameter_space: Record<string, (number | boolean | string)[]>;
    stop_policy: {maxDurationSeconds?: number | null};
  };
  snapshot: {
    strategy: {id: string | null; version: number; strategy_type: string; algorithm_revision: string | number; params: Record<string, unknown>};
    universe_summary: {symbol_count: number; basketName?: string; membershipSemantics?: string};
    initial_trial_count: number; discovery_budget: number; holdout_reserved: number;
  };
}
export interface ResearchStep {
  id: string; plan_id: string; sequence: number; step_type: string; executor_type: string; status: string;
  experiment_id: string | null; error_code: string | null; error_detail: string | null;
}
export interface TopicAITask {
  id: string; task_type: string; executor_type: string; status: string; version: number;
  result: {analysis?: string; outcome?: string; analysis_truncated?: boolean} | null;
  error: {error_code: string; message: string} | null;
}
export interface TopicDetail {
  topic: ResearchTopic; source: ResearchSource; plan: ResearchPlan | null;
  steps: ResearchStep[]; ai_tasks: TopicAITask[];
  activity: {id: string; tool: string; result_status: string; error_code: string | null; created_at: string}[];
  experiments: {id: string; status: string; progress: Record<string, string | number | null>}[];
  evidence: {uri: string; status: string}[];
  conclusion: {text: string; evidence_refs: string[]; created_at: string} | null;
}
