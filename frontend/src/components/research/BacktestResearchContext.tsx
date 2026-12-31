import { useState } from 'react';
import { replayResearchBacktest } from '@/api/research';
import { Button } from '@/components/workspace/Button';
import { WorkspaceDialog } from '@/components/workspace/WorkspaceDialog';
import { conditions } from '@/components/backtests/catalog';
import Link from '@/components/workspace/WorkspaceLink';
import { useWorkspaceRouter as useRouter } from '@/components/workspace/WorkspaceTabContext';
import { useI18n } from '@/i18n/provider';
import { versionControlMessages } from '@/i18n/messages/version-control';
import type { BacktestResearchContext as Context } from '@/types/backtest';
import type { StrategyReplay } from '@/types/strategy';
import { safeExperimentReturn } from '@/utils/researchNavigation';
import styles from '@/styles/Research.module.css';

function ResearchReplay({ topicId, runId }: { topicId: string; runId: string }) {
  const { locale } = useI18n();
  const copy = versionControlMessages[locale];
  const [requestKey, setRequestKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [report, setReport] = useState<StrategyReplay>();
  const close = () => { if (!busy) setRequestKey(''); };
  async function replay() {
    setBusy(true);
    setError('');
    try {
      setReport(await replayResearchBacktest(topicId, runId, requestKey));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : copy.noArchive);
    } finally {
      setBusy(false);
    }
  }
  return <>
    <Button onClick={() => { setReport(undefined); setError(''); setRequestKey(crypto.randomUUID()); }}>{copy.replay}</Button>
    {requestKey && <WorkspaceDialog open onOpenChange={open => { if (!open) close(); }}
      title={copy.replay} description={runId} size="form" footer={<>
        <Button disabled={busy} onClick={close}>{report ? copy.close : copy.cancel}</Button>
        {!report && <Button variant="primary" disabled={busy} onClick={() => void replay()}>
          {busy ? copy.busy : copy.confirm + ' · ' + copy.replay}
        </Button>}
      </>}>
      {error && <p role="alert" className={styles.error}>{error}</p>}
      {report ? <div style={{ overflowWrap: 'anywhere' }}>
        <strong role="status">{report.matched ? copy.matched : copy.different}</strong>
        {report.first_difference && <p>{copy.first} · {report.first_difference}</p>}
        <p>{copy.replay} · {report.replay_id}</p>
        <p>{copy.build} · r{report.algorithm_revision} · {report.binary_sha256}</p>
      </div> : <p>{copy.replayTip}</p>}
    </WorkspaceDialog>}
  </>;
}

export default function BacktestResearchContext({ context, replayId }: { context: Context | null; replayId?: string }) {
  const { locale } = useI18n(); const zh = locale === 'zh-CN'; const router = useRouter();
  if (!context) return null;
  const c = context;
  const scenario = conditions(c, zh);
  return <nav className={styles.contextBar} aria-label={zh ? '研究上下文' : 'Research context'}>
    <Link href={`/research/${c.topic_id}?tab=evidence&experiment=${c.experiment_id}`}>{c.topic_title}</Link><span>{zh ? '方案' : 'Plan'} v{c.plan_revision ?? '—'}</span>
    <Link href={safeExperimentReturn(router.query.returnTo, c.experiment_id)}>{(c.experiment_name !== c.topic_title && c.experiment_name) || (zh ? '返回实验与比较' : 'Back to experiment & comparison')} →</Link>
    <span>R{c.round_ordinal ?? '—'} · {zh ? '候选' : 'Candidate'} {c.candidate_ordinal == null ? '—' : c.candidate_ordinal + 1}</span>{scenario && <span>{scenario}</span>}
    {replayId && <ResearchReplay topicId={c.topic_id} runId={replayId} />}
  </nav>;
}
