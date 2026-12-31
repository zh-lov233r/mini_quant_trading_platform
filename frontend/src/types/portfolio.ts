import type { StrategyType } from "./strategy";

export interface PortfolioMember {
  key: string;
  name: string;
  strategy_type: StrategyType;
  strategy_id: string | null;
  parameter_options?: Record<string,number|string|boolean>[];
  strategy_overrides: Record<string, number | string | boolean>;
  priority: number;
  weight: number | null;
}

export interface PortfolioPlan {
  name: string;
  members: PortfolioMember[];
  start: string;
  end: string;
  universe: "symbols" | "annual_liquid";
  symbols: string[];
  top: number;
  capital: number;
  search?: boolean;
  distribution: "class" | "member" | "custom";
  cash_fraction: number;
  pool: "shared" | "independent";
  execution: "separate" | "net";
  allocation: "target" | "proportional" | "priority";
  year: "remove" | "retain" | "reset";
  weighting: "drift" | "equal" | "inverse" | "market" | "combined" | "risk_budget";
  cadence: "monthly" | "quarterly";
  adjustment: "natural" | "active";
  concentration: "monitor" | "block" | "trim";
  limit: number;
  exposure: number;
  names: number;
  brake: "none" | "pause" | "reduce";
  threshold: number;
  commission_bps: number;
  minimum: number;
  slippage_bps: number;
  fee_policy: "capped" | "full" | "reserve";
  persist: "summary" | "full";
}
export interface PortfolioReview {
  review: string;
  binary: string;
  engine: string;
  members: { key: string; name: string; strategy_type: StrategyType; params: Record<string, unknown>;
    algorithm_revision: number; weight: number; budget: number; priority: number; params_hash: string }[];
  periods: { start: string; end: string; cut: string | null; active: number[]; coverage: number[] }[];
  estimated_rows: number;
  estimated_replays?: number|null;
  alternatives?: {key:string;parent_key:string;overrides:Record<string,number|string|boolean>;grade?:string|null;research_preset?:string|null}[];
  excluded_figis: string[];
}
export interface PortfolioRun extends Pick<PortfolioPlan,"fee_policy"|"commission_bps"|"minimum"|"slippage_bps"> {
  id: string;
  name: string;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  progress: number;
  source_id: string | null;
  created_at: string;
  updated_at: string;
  error_code: string | null;
  error_detail: string | null;
  persist: PortfolioPlan["persist"];
}
export type PortfolioSection = "daily" | "fills" | "signals" | "allocations" | "positions" | "rejections";
export type PortfolioValue = number | string | boolean | null | number[];
export interface LedgerRecord {
  day: number; date: string;
  [field: string]: PortfolioValue;
}
export interface PortfolioPage {
  total: number; offset: number; limit: number; items: LedgerRecord[];
}
export type Statistics = Record<string, number | null>;
export interface PortfolioDetail extends PortfolioRun {
  spec: PortfolioPlan;
  snapshot: PortfolioReview;
  inputs: string | null;
  summary: {
    metrics: Record<string, number | string | boolean | null>; spy: Statistics; counts: Record<string, number>;
    members: { member: string; period: number; pnl: number; fees: number; slippage: number;
      requested: number; assigned: number; used: number; closed: number; wins: number }[];
    years: Record<string, Statistics>; regimes: Record<string, Statistics>;
    risk_attribution?: {keys:string[];observations:number;share:(number|null)[];correlation:(number|null)[][]};
    rolling?: {decisions:{year:number;trained_from:number;validated_on:number;keys:string[];weighting:PortfolioPlan["weighting"];cash:number}[];metrics:Statistics;years:Record<string,Statistics>;regimes:Record<string,Statistics>;exit_policy:string}|null;
    candidates?: {keys:string[];cash:number;weighting:PortfolioPlan["weighting"];weights:number[];path:string|null;metrics:Statistics;error?:string;selection_reason?:"unavailable"|"no_closes"|"dominated"|"frontier"|"shortlist";shortlisted?:boolean}[];
    path: string|null; baseline_error?:string; matched_source?: boolean; first_difference?: string | null;
    rows: Partial<Record<PortfolioSection, number>>;
  } | null;
}
