import Link from '@/components/workspace/WorkspaceLink';
import { useWorkspaceRouter as useRouter } from '@/components/workspace/WorkspaceTabContext';
import { useI18n } from '@/i18n/provider';
import type { BacktestResearchContext as Context } from '@/types/backtest';
import { safeExperimentReturn } from '@/utils/researchNavigation';
import styles from '@/styles/Research.module.css';
export default function BacktestResearchContext({ context }: { context: Context | null }) {
  const { locale } = useI18n(); const zh = locale === 'zh-CN'; const router = useRouter();
  if (!context) return null;
  const c = context;
  return <nav className={styles.contextBar} aria-label={zh ? '研究上下文' : 'Research context'}>
    <Link href={`/research/${c.topic_id}?tab=evidence&experiment=${c.experiment_id}`}>{c.topic_title}</Link><span>{zh ? '方案' : 'Plan'} v{c.plan_revision ?? '—'}</span>
    <Link href={safeExperimentReturn(router.query.returnTo, c.experiment_id)}>{c.experiment_name || (zh ? '返回实验与比较' : 'Back to experiment & comparison')} →</Link>
    <span>R{c.round_ordinal ?? '—'} · {zh ? '候选' : 'Candidate'} {c.candidate_ordinal == null ? '—' : c.candidate_ordinal + 1}</span><span>{c.sample_kind === 'in_sample' ? (zh ? '样本内' : 'In sample') : c.sample_kind === 'out_of_sample' ? (zh ? '样本外' : 'Out of sample') : c.sample_kind || '—'} · {c.cost_scenario || '—'}</span>
  </nav>;
}
