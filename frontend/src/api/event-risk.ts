import {researchBrowser} from './research-browser';
import type {CoverageAttestation, CoverageCreate, CoverageSummary, EventContent, EventCreate, EventDecision, EventDetail, EventPage, EventRevision, EventStatus, EventType} from '@/types/event-risk';

const base = '/api/event-risk';
const write = (method: string, body: unknown, key: string): RequestInit => ({method, headers: {'Idempotency-Key': key}, body: JSON.stringify(body)});
export function listRiskEvents(options: {q?: string; status?: EventStatus; event_type?: EventType; instrument_id?: number; offset?: number} = {}) {
  const query = new URLSearchParams({limit: '20', offset: String(options.offset ?? 0)});
  for (const [key, value] of Object.entries(options)) if (value !== undefined && value !== '') query.set(key, String(value));
  return researchBrowser<EventPage>(`${base}/events?${query}`);
}
export const getRiskEvent = (id: string) => researchBrowser<EventDetail>(`${base}/events/${encodeURIComponent(id)}`);
export const createRiskEvent = (event: EventCreate, key: string) => researchBrowser<EventDetail>(`${base}/events`, write('POST', event, key));
export const editRiskEvent = (id: string, expected_revision: number, content: EventContent, key: string) => researchBrowser<EventDetail>(`${base}/events/${encodeURIComponent(id)}`, write('PUT', {...content, expected_revision}, key));
export const importRiskEvents = (events: unknown, key: string) => researchBrowser<EventDetail[]>(`${base}/events/import`, write('POST', {events}, key));
export const reviewRiskEvent = (event: EventRevision, decision: EventDecision, reason: string, key: string) => researchBrowser<EventDetail>(`${base}/events/${encodeURIComponent(event.event_id)}/revisions/${event.revision}/review`, write('POST', {decision, reason, expected_status: event.status}, key));
export const listEventCoverage = (offset = 0) => researchBrowser<EventPage<CoverageAttestation>>(`${base}/coverage/attestations?limit=20&offset=${offset}`);
export const createEventCoverage = (value: CoverageCreate, key: string) => researchBrowser<CoverageAttestation>(`${base}/coverage/attestations`, write('POST', value, key));
export const reviewEventCoverage = (value: CoverageAttestation, decision: EventDecision, reason: string, key: string) => researchBrowser<CoverageAttestation>(`${base}/coverage/attestations/${encodeURIComponent(value.id)}/review`, write('POST', {decision, reason, expected_status: value.status}, key));
export function checkEventCoverage(instrumentIds: number[], start: string, end: string) {
  const query = new URLSearchParams({date_start: start, date_end: end});
  instrumentIds.forEach(id => query.append('instrument_ids', String(id)));
  return researchBrowser<CoverageSummary>(`${base}/coverage?${query}`);
}
