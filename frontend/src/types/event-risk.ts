export type EventType = 'clinical_result' | 'regulatory_decision';
export type EventStatus = 'pending_review' | 'approved' | 'rejected' | 'withdrawn';
export type EventDecision = 'approve' | 'reject' | 'withdraw';
export interface EventRiskPolicy {
  version: 'event-risk-v1';
  entry_blackout_sessions: 5;
  resume_after_complete_sessions: 2;
}
export interface EventSource {
  source_url: string;
  source_authority: 'issuer' | 'regulator';
  source_published_at: string;
  source_excerpt: string;
}
export interface EventContent extends EventSource {
  title: string;
  earliest_date: string;
  latest_date: string;
  date_precision: 'day' | 'month' | 'quarter';
  lifecycle: 'expected' | 'resolved' | 'cancelled';
  actual_date: string | null;
}
export interface EventCreate extends EventContent { instrument_id: number; event_type: EventType }
export interface EventReviewState {
  id: string;
  source_sha256: string;
  status: EventStatus;
  recorded_at: string;
  reviewed_at: string | null;
  review_reason: string | null;
  withdrawn_at: string | null;
  withdrawal_reason: string | null;
}
export interface EventRevision extends EventCreate, EventReviewState {
  symbol: string | null;
  event_id: string;
  revision: number;
  current_revision: number;
}
export interface EventDetail { event_id: string; current_revision: number; revisions: EventRevision[] }
export interface EventPage<T = EventRevision> { items: T[]; total: number; limit: number; offset: number }
export interface CoverageCreate {
  instrument_id: number;
  date_start: string;
  date_end: string;
  sources: EventSource[];
  note: string;
}
export interface CoverageAttestation extends CoverageCreate, EventReviewState { symbol: string | null }
export type CoverageState = 'unknown' | 'covered_no_event' | 'known_events';
export interface CoverageSummary {
  date_start: string;
  date_end: string;
  qualified: boolean;
  total_instruments: number;
  counts: Record<CoverageState, number>;
  unknown_instrument_ids: number[];
  items: {instrument_id: number; symbol: string | null; state: CoverageState; event_count: number; attestation_ids: string[]}[];
}
