import { Button } from '@/components/workspace/Button';
import { useI18n } from '@/i18n/provider';
import { researchGuideMessages } from '@/i18n/messages/research-guide';
import type { ResearchGuide as Guide } from '@/types/research-topics';
import { nextAction } from '@/utils/researchWorkspace';
import styles from './ResearchGuide.module.css';

const stages = ['planning', 'approval', 'execution', 'conclusion', 'adoption'] as const;
export default function ResearchGuide({guide, onPrimary}: {guide: Guide; onPrimary: () => void}) {
  const {locale} = useI18n(), m = researchGuideMessages[locale];
  return <section className={styles.guide} aria-label={m.title}>
    <ol className={styles.stages}>{stages.map((stage, index) => <li key={stage} aria-current={stage === guide.stage ? 'step' : undefined}><span>{index + 1}</span>{m.stages[stage]}</li>)}</ol>
    <div className={styles.next}><div><strong>{m.stages[guide.stage]}</strong><p aria-live='polite'>{m.notices[guide.notice]}</p></div><Button type='button' variant='primary' onClick={onPrimary}>{nextAction(guide.primary_action, locale)}</Button></div>
  </section>;
}
