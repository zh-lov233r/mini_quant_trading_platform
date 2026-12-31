import type {BacktestPersistLevel, ClosedBatchMetrics} from './backtest';

export interface DateWindow {
  startDate: string;
  endDate: string;
}

export interface CostScenario {
  name: string;
  commissionBps: number;
  commissionMin: number;
  slippageBps: number;
}

export interface FixedMatrixSelectionPolicy {
  kind: 'oos_cost_robustness';
  cost_scenarios?: ['base', 'stress'];
}

export interface FixedMatrixSelection {
  status: 'qualified' | 'not_qualified' | 'insufficient_evidence';
  policy: FixedMatrixSelectionPolicy;
  policy_hash: string;
  experiment_id: string;
  baseline_candidate_id: string;
  baseline_strategy_id: string;
  baseline_params_hash: string;
  baseline_trial_id: string | null;
  baseline_run_id: string | null;
  selected_candidate_id: string | null;
  selected_params_hash: string | null;
  selected_at: string;
  candidates: {
    candidate_id: string;
    params_hash: string;
    status: FixedMatrixSelection['status'];
    archive_reason?: string | null;
    stress_excess_return: number | null;
    checks: {
      metric: 'excess_return' | 'max_drawdown';
      cost_scenario: 'base' | 'stress';
      operator: 'gt' | 'lte';
      value: number | null;
      reference: number | null;
      passed: boolean;
      reason: string | null;
      trial_id: string | null;
      run_id: string | null;
    }[];
  }[];
}

export interface PointInTimeUniversePolicy {
  type: "point_in_time_liquid";
  assetTypes: string[];
  exchanges: string[];
  minUnadjustedClose: number;
  minDollarVolume20: number;
  minHistorySessions: number;
  membershipAsOf: "signal_close";
  existingPositionPolicy: "exit_only";
  delistingValuePolicy: "zero_with_last_close_sensitivity";
}

export interface SupportResistanceValidationProtocol {
  kind: "support_resistance_effectiveness_v3";
  maxBacktests: 200;
  bootstrapSeed: 20260828;
  bootstrapReplicates: 10000;
  eventHorizons: [1, 5, 10, 20, 40];
  dedupeSessions: 40;
  reportFormats: ["json", "markdown_zh", "markdown_en", "pdf_zh", "pdf_en"];
}

export type ResearchTargetMetric =
  | "total_return"
  | "sharpe"
  | "max_drawdown"
  | "excess_return";

export interface TargetMetricCondition {
  metric: ResearchTargetMetric;
  operator: "gte" | "lte";
  value: number;
  sampleKind: "in_sample" | "out_of_sample";
  costScenario: string;
}

export interface ExperimentStopPolicy {
  maxDurationSeconds?: number | null;
  targetMetric?: TargetMetricCondition | null;
}

export interface ExperimentSpec {
  persistLevel?: BacktestPersistLevel;
  eventRisk?: import('./event-risk').EventRiskPolicy | null;
  name: string;
  hypothesis: string;
  strategyId: string;
  basketId?: string | null;
  symbols?: string[];
  universePolicy?: PointInTimeUniversePolicy;
  validationProtocol?: SupportResistanceValidationProtocol;
  inSample?: DateWindow;
  outOfSample?: DateWindow;
  parameterGrid?: Record<string, unknown[]>;
  costScenarios?: CostScenario[];
  initialCash: number;
  benchmarkSymbol?: string | null;
  stopPolicy?: ExperimentStopPolicy | null;
}

export interface ExperimentRound {
  id: string;
  experimentId: string;
  ordinal: number;
  status: string;
  proposal: Record<string, unknown>;
  validationIssues: Array<Record<string, unknown>>;
  resultSummary: Record<string, unknown>;
  startedAt: string | null;
  finishedAt: string | null;
}

export interface ExperimentCandidate {
  id: string;
  experimentId: string;
  roundId: string;
  ordinal: number;
  overrides: Record<string, unknown>;
  params: Record<string, unknown>;
  paramsHash: string;
  rationale: string | null;
  aggregateMetrics: Record<string, unknown>;
  paretoRank: number | null;
  promotedStrategyId: string | null;
  isBaseline: boolean;
}

export interface ExperimentTermination {
  reason: "all_trials_completed" | "time_limit_reached" | "target_reached" | string;
  earlyStopped: boolean;
  triggeredConditions: Array<Record<string, unknown>>;
  stoppedAt?: string;
}

export interface ExperimentReport extends Record<string, unknown> {
  status?: string;
  disclaimer?: string;
  termination?: ExperimentTermination;
  counts?: Record<string, number>;
  bestOutOfSampleTrial?: {
    trialId: string;
    costScenario?: string | null;
    backtestRunId?: string | null;
    metrics?: Record<string, unknown>;
  } | null;
}

export interface ResearchExperiment {
  id: string;
  parentExperimentId: string | null;
  studyKind: string;
  researchTopicId: string;
  status: string;
  spec: ExperimentSpec & Record<string, unknown>;
  runManifest: Record<string, unknown>;
  progress: Record<string, number | string | null>;
  /** Execution summary; full saved evidence is read through getReportSection. */
  report: ExperimentReport;
  errorCode: string | null;
  errorMessage: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  createdAt: string | null;
  updatedAt: string | null;
}

export interface ExperimentTrial {
  id: string;
  trialKey: string;
  ordinal: number;
  status: string;
  sampleKind: "in_sample" | "out_of_sample" | string;
  costScenario: string;
  params: Record<string, unknown>;
  paramsHash: string;
  windowStart: string;
  windowEnd: string;
  costConfig: Record<string, unknown>;
  backtestRunId: string | null;
  backtestDeletedAt: string | null;
  candidateId: string | null;
  metrics: Record<string, unknown> & ClosedBatchMetrics;
  attempt: number;
  errorCode: string | null;
  errorMessage: string | null;
  cancelRequestedAt: string | null;
}

export interface ArtifactTrialRetry { trial_id: string; status: 'queued'; next_attempt: number; }

export interface ResearchWorkerStatus {
  enabled: boolean;
  state: "disabled" | "idle" | "running" | "stopping" | "failed";
  configured_concurrency: number;
  active_trials: number;
  available_slots: number;
  queued_trials: number;
  checked_at: string;
}

export type ReportSource = 'report' | 'spec' | 'manifest';
export interface ReportField {
  key: string;
  kind: 'object' | 'array' | 'value';
  value: string | number | boolean | null;
  total: number;
  truncated: boolean;
}
export interface ReportSection {
  kind: 'object' | 'array' | 'text' | 'value';
  value: string | number | boolean | null;
  items: (ReportField & { fields: ReportField[] })[];
  total: number;
  offset: number;
  next_offset: number | null;
}
