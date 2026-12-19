import type {ResearchPlan} from './research-topics';
export interface EngineeringSpec {
  base_commit: string; allowed_paths: string[]; parameter_contract: Record<string, unknown>; required_features: string[]; turn_timeout_seconds: number | null;
  name: string; strategy_type: string; rules: string; acceptance_criteria: string[];
  research_plan: ResearchPlan['spec']; model: string; effort: string;
  max_turns: number; max_builds: number; max_duration_seconds: number;
}
export interface EngineeringRun {
  id: string; topic_id: string; revision: number;
  status: 'draft'|'queued'|'developing'|'validating'|'ready'|'researching'|'awaiting_adoption'|'completed'|'failed'|'cancelled'|'uncertain';
  spec: EngineeringSpec; approved_at: string|null; base_commit: string|null; source_commit: string|null;
  turn_count: number; build_count: number; result: Record<string,unknown>;
  error_code: string|null; error_message: string|null; created_at: string; updated_at: string;
}
export interface RuntimeArtifact {
  id: string; engineering_run_id: string; topic_id: string; status: string; strategy_type: string;
  algorithm_revision: number; source_commit: string; artifact_sha256: string; manifest: Record<string,unknown>;
  created_at: string; expires_at: string|null;
}

export interface EngineeringPreparation {base_commit:string;allowed_paths:string[];supported_features:string[];candidate_test_path:string;}
