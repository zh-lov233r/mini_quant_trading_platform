import {afterEach, expect, it, vi} from 'vitest';
import {researchBrowser} from './research-browser';
import {checkEventCoverage, editRiskEvent, reviewRiskEvent} from './event-risk';
import type {EventContent, EventRevision} from '@/types/event-risk';

vi.mock('./research-browser', () => ({researchBrowser: vi.fn().mockResolvedValue({})}));
afterEach(() => vi.clearAllMocks());
it('reviews the displayed revision and expected status with a stable retry key', async () => {
  const revision = {event_id: 'event/id', revision: 2, status: 'pending_review'} as EventRevision;
  await reviewRiskEvent(revision, 'approve', 'Verified official source', 'review-key');
  await reviewRiskEvent(revision, 'approve', 'Verified official source', 'review-key');
  const calls = vi.mocked(researchBrowser).mock.calls;
  expect(calls[0]).toEqual(calls[1]);
  expect(calls[0][0]).toBe('/api/event-risk/events/event%2Fid/revisions/2/review');
  expect(calls[0][1]?.headers).toEqual({'Idempotency-Key': 'review-key'});
  expect(JSON.parse(String(calls[0][1]?.body))).toEqual({decision: 'approve', reason: 'Verified official source', expected_status: 'pending_review'});
});
it('preserves uncertain date intervals and exact publication time in new revisions', async () => {
  const content: EventContent = {title: 'Trial result', earliest_date: '2025-12-01', latest_date: '2025-12-31', date_precision: 'month', lifecycle: 'resolved', actual_date: '2025-12-11', source_url: 'https://issuer.example/results', source_authority: 'issuer', source_published_at: '2025-12-11T12:00:00Z', source_excerpt: 'Official result'};
  await editRiskEvent('event', 1, content, 'edit-key');
  expect(JSON.parse(String(vi.mocked(researchBrowser).mock.calls[0][1]?.body))).toEqual({...content, expected_revision: 1});
  await checkEventCoverage([1, 3280], '2024-01-01', '2025-12-31');
  const query = new URL(`https://local${vi.mocked(researchBrowser).mock.calls[1][0]}`).searchParams;
  expect(query.getAll('instrument_ids')).toEqual(['1', '3280']);
  expect(query.get('date_start')).toBe('2024-01-01');
  expect(query.get('date_end')).toBe('2025-12-31');
});
