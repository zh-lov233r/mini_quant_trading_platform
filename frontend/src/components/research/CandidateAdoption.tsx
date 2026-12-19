import { useCallback, useEffect, useRef, useState } from 'react';
import Link from '@/components/workspace/WorkspaceLink';
import { Button } from '@/components/workspace/Button';
import { WorkspaceDialog, WorkspaceConfirmDialog } from '@/components/workspace/WorkspaceDialog';
import { getCandidateAdoption, verifyResearchCandidate, adoptResearchCandidate } from '@/api/research-topics';
import { useResearchQuery } from '@/hooks/useResearchQuery';
import { useI18n } from '@/i18n/provider';
import { researchPathMessages } from '@/i18n/messages/research-paths';
import OutcomeReview from './OutcomeReview';
import type { ExperimentCandidate } from '@/types/research';
import styles from '@/styles/Research.module.css';

export default function CandidateAdoption({topicId, candidate, onChange, onClose}: {topicId: string; candidate: ExperimentCandidate | null; onClose: () => void; onChange: () => Promise<unknown>}) {
  const {locale} = useI18n(), m = researchPathMessages[locale];
  const [confirm, setConfirm] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState(''), [name, setName] = useState('');
  useEffect(()=>{setName('');setError('');setConfirm(false);},[candidate?.id]);
  const request = useRef({payload: '', key: ''}), locked = useRef(false);
  const fetcher = useCallback(() => getCandidateAdoption(topicId, candidate?.id || ''), [topicId, candidate?.id]);
  const query = useResearchQuery(fetcher, result => !['queued', 'running'].includes(result.status), Boolean(candidate));
  async function act(action: 'verify' | 'adopt') {
    if (!candidate || candidate.isBaseline || locked.current) return; locked.current = true; setBusy(true); setError('');
    const payload = JSON.stringify([action, candidate.id, name]);
    if (request.current.payload !== payload) request.current = {payload, key: crypto.randomUUID()};
    try {
      if (action === 'verify') await verifyResearchCandidate(topicId, candidate.id, request.current.key);
      else await adoptResearchCandidate(topicId, candidate.id, name.trim() || undefined, request.current.key);
      setConfirm(false); await query.refresh(); await onChange();
    } catch (err) {setError(err instanceof Error ? err.message : String(err));}
    finally {locked.current = false; setBusy(false);}
  }
  return <WorkspaceDialog size='wide' title={`${m.reviewOutcome} · ${m.candidate} ${candidate ? candidate.ordinal + 1 : ''}`} open={Boolean(candidate)} onOpenChange={value=>{if(!value)onClose();}}>
    <div className={styles.stack}>{candidate&&<OutcomeReview topicId={topicId} candidate={candidate}/>}<p>{m.verificationNote}</p>
      {(error || query.error || query.data?.error) && <p role='alert' className={styles.error}>{error || query.error || query.data?.error}</p>}
      <div className={styles.toolbar}><strong>{query.data ? m[query.data.status] : m.unavailable}</strong><Button type='button' variant='secondary' disabled={query.loading || busy} onClick={() => void query.refresh()}>{m.refresh}</Button></div>
      {query.data?.verification_run_id && <Link href={`/backtests/${query.data.verification_run_id}`}>{locale === 'zh-CN' ? '查看验证回测' : 'Inspect verification run'} →</Link>}
      {query.data?.outcome_id && !query.data.strategy_id && <Link href={`/research/${topicId}?tab=conclusion`}>{m.adopted_pending_integration} →</Link>}
      {query.data?.strategy_id && <Link href={`/strategies/${query.data.strategy_id}`}>{m.adopted} →</Link>}
      {query.data && ['not_verified', 'failed'].includes(query.data.status) && <Button type='button' variant='primary' disabled={busy} onClick={() => void act('verify')}>{busy ? m.busy : m.verify}</Button>}
      {query.data?.status === 'verified' && <><label className={styles.label}>{m.outcomeName}<input className={`${styles.input} ${styles.search}`} maxLength={128} value={name} onChange={e => setName(e.target.value)} /></label><p>{m.adoptionNote}</p><Button type='button' variant='primary' disabled={busy} onClick={() => setConfirm(true)}>{m.adopt}</Button></>}
    </div>
    <WorkspaceConfirmDialog open={confirm} onOpenChange={setConfirm} title={m.adopt} confirmLabel={m.adopt} cancelLabel={m.close} confirming={busy} onConfirm={() => void act('adopt')}>{m.adoptionNote}{error&&<p role='alert' className={styles.error}>{error}</p>}</WorkspaceConfirmDialog>
  </WorkspaceDialog>;
}
