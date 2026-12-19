import { useState } from 'react';
import { Button } from '@/components/workspace/Button';
import { listExperimentCandidates } from '@/api/research';
import { useI18n } from '@/i18n/provider';
import { researchGuideMessages } from '@/i18n/messages/research-guide';
import { researchPathMessages } from '@/i18n/messages/research-paths';
import type { ExperimentCandidate } from '@/types/research';
import type { ResearchGuide } from '@/types/research-topics';
import CandidateAdoption from './CandidateAdoption';
import styles from '@/styles/Research.module.css';

export default function TopicCandidates({topicId, candidates, candidateCount, onChange}: {topicId: string; candidateCount: number; candidates: ResearchGuide['candidates']; onChange: () => Promise<unknown>}) {
  const {locale} = useI18n(), m = researchGuideMessages[locale], labels = researchPathMessages[locale];
  const [selected, setSelected] = useState<ExperimentCandidate | null>(null), [busy, setBusy] = useState(''), [error, setError] = useState('');
  async function review(candidate: ResearchGuide['candidates'][number]) {
    setBusy(candidate.id); setError('');
    try {
      const rows = await listExperimentCandidates(candidate.experiment_id);
      const row = rows.find(item => item.id === candidate.id);
      if (!row) throw new Error(m.reviewError);
      setSelected(row);
    } catch (err) { setError(err instanceof Error ? err.message : String(err)); }
    finally { setBusy(''); }
  }
  return <section className={styles.stack} aria-label={m.candidates}>
    <h2>{m.candidates}</h2><p className={styles.muted}>{candidates.length ? m.optional : m.noCandidates}</p>
    {candidateCount > candidates.length && <p>{locale === 'zh-CN' ? `显示 ${candidates.length} / ${candidateCount} 个候选，优先显示验证中的候选；其余候选可在实验与比较中审阅。` : `Showing ${candidates.length} of ${candidateCount} candidates, with verification in progress first. Review the remaining candidates in Experiments & Comparison.`}</p>}
    {error && <p role='alert' className={styles.error}>{error}</p>}
    {candidates.map((candidate, index) => <article key={candidate.id} className={styles.card}><div><strong>{m.candidate} {index + 1}</strong><p>{labels[candidate.status]}</p></div><Button type='button' variant='secondary' disabled={Boolean(busy)} onClick={() => void review(candidate)}>{busy === candidate.id ? m.load : m.review}</Button></article>)}
    <CandidateAdoption topicId={topicId} candidate={selected} onClose={() => setSelected(null)} onChange={onChange}/>
  </section>;
}
