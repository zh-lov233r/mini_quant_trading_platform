import {useState} from 'react';
import {Button} from '@/components/workspace/Button';
import {useI18n} from '@/i18n/provider';
import {eventRiskMessages} from '@/i18n/messages/event-risk';
import type {EventDecision, EventReviewState, EventSource} from '@/types/event-risk';
import styles from '@/styles/Research.module.css';

const timestamp = (value: string, locale: string) => new Date(value).toLocaleString(locale, {timeZone: 'UTC', timeZoneName: 'short'});

export function EventSourceEvidence({source}: {source: EventSource}) {
  const {locale} = useI18n(), m = eventRiskMessages[locale];
  return <div className={styles.evidence}><a href={source.source_url} target="_blank" rel="noopener noreferrer">{source.source_url}</a><p>{m[source.source_authority]} · {m.published}: {timestamp(source.source_published_at, locale)}</p><p className={styles.prose}>{source.source_excerpt}</p></div>;
}
export function EventReview({item, busy, onReview}: {item: EventReviewState; busy: boolean; onReview: (decision: EventDecision, reason: string) => Promise<void>}) {
  const {locale} = useI18n(), m = eventRiskMessages[locale];
  const [reason, setReason] = useState('');
  return <div className={styles.stack}><dl className={styles.metrics}><div><dt>{m.recorded}</dt><dd>{timestamp(item.recorded_at, locale)}</dd></div><div><dt>{m.reviewed}</dt><dd>{item.reviewed_at ? timestamp(item.reviewed_at, locale) : '—'}</dd></div></dl>
    <p className={styles.small}>{m.hash}: {item.source_sha256}</p>{item.review_reason && <p>{m.reason}: {item.review_reason}</p>}{item.withdrawal_reason && <p>{m.withdraw}: {item.withdrawal_reason}</p>}
    {(item.status === 'pending_review' || item.status === 'approved') && <><p className={styles.muted}>{m.reviewNote}</p><label className={styles.label}>{m.reason}<textarea className={styles.input} maxLength={4000} value={reason} onChange={e => setReason(e.target.value)}/></label><div className={styles.toolbar}>{(item.status === 'approved' ? ['withdraw'] as const : ['approve', 'reject'] as const).map(decision => <Button key={decision} variant={decision === 'approve' ? 'primary' : 'secondary'} disabled={busy || !reason.trim()} onClick={() => void onReview(decision, reason)}>{m[decision]}</Button>)}</div></>}
  </div>;
}
