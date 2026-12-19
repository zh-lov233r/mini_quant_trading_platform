import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {afterEach, expect, it, vi} from 'vitest';
import {EventReview} from './EventReview';
import {EventEditor} from './EventRiskForms';
import {eventRiskMessages} from '@/i18n/messages/event-risk';
import type {EventReviewState} from '@/types/event-risk';

const language = vi.hoisted(() => ({locale: 'zh-CN' as 'zh-CN' | 'en-US'}));
vi.mock('@/i18n/provider', () => ({useI18n: () => ({locale: language.locale})}));
afterEach(() => {language.locale = 'zh-CN';});
const item: EventReviewState = {id: 'revision-1', source_sha256: 'a'.repeat(64), status: 'pending_review', recorded_at: '2026-11-24T00:00:00Z', reviewed_at: null, review_reason: null, withdrawn_at: null, withdrawal_reason: null};
it('requires a reason before human review and offers only withdrawal after approval, in both languages', () => {
  for (const locale of ['zh-CN', 'en-US'] as const) {
    language.locale = locale; const m = eventRiskMessages[locale];
    const pending = renderToStaticMarkup(createElement(EventReview, {item, busy: false, onReview: async () => {}}));
    expect(pending).toContain(m.approve); expect(pending).toContain(m.reject);
    expect(pending).toContain('UTC');
    expect(pending.match(/disabled=""/g)).toHaveLength(2);
    const approved = renderToStaticMarkup(createElement(EventReview, {item: {...item, status: 'approved'}, busy: false, onReview: async () => {}}));
    expect(approved).toContain(m.withdraw); expect(approved).not.toContain(m.approve); expect(approved).not.toContain(m.reject);
  }
});
it('keeps a month-wide expectation separate from the confirmed result day', () => {
  const html = renderToStaticMarkup(createElement(EventEditor, {initial: {instrument_id: 3280, event_type: 'clinical_result', title: 'Trial', earliest_date: '2025-12-01', latest_date: '2025-12-31', date_precision: 'month', lifecycle: 'resolved', actual_date: '2025-12-11', source_url: 'https://issuer.example/event', source_authority: 'issuer', source_published_at: '2025-12-11T12:00:00Z', source_excerpt: 'Result'}, busy: false, onCancel: () => {}, onSave: async () => {}}));
  expect(html).toContain('value="2025-12-01"'); expect(html).toContain('value="2025-12-31"'); expect(html).toContain('value="2025-12-11"'); expect(html).toContain('value="2025-12-11T12:00:00Z"');
});
