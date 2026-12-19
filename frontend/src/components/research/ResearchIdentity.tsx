import Link from '@/components/workspace/WorkspaceLink';
import { useI18n } from '@/i18n/provider';
import { researchPathMessages } from '@/i18n/messages/research-paths';
import {isAdaptiveResearchPlan} from '@/types/research-topics';
import type { ResearchTopic, ResearchPlan } from '@/types/research-topics';
import { flatten, parameterName, parameterValue } from '@/utils/researchWorkspace';
import { recordValue } from '@/utils/researchComparison';
import { Parameters } from './WorkspacePanels';
import styles from '@/styles/Research.module.css';

export default function ResearchIdentity({ topic, plan }: { topic: ResearchTopic; plan: ResearchPlan | null }) {
  const { locale } = useI18n(); const m = researchPathMessages[locale];
  const baseline = topic.baseline_snapshot;
  const before = flatten(recordValue(baseline?.params));
  const overrides = flatten((plan&&isAdaptiveResearchPlan(plan)?plan.spec.strategy_overrides:{}));
  const changes = Object.entries(overrides).filter(([key, value]) => JSON.stringify(before[key]) !== JSON.stringify(value));
  return <section className={styles.stack}>
    <h2>{m[topic.research_kind]}</h2>
    {topic.research_kind === 'improve_strategy' ? <>
      <h3>{m.baseline}</h3><p>{topic.baseline_strategy_id ? <Link href={`/strategies/${topic.baseline_strategy_id}`}>{String(baseline?.name || topic.source.name || topic.baseline_strategy_id)} · v{String(baseline?.version ?? topic.source.version ?? '—')}</Link> : '—'}</p>
      <p className={styles.small}>{baseline?.algorithm_revision == null ? m.unknownAlgorithm : `${String(baseline.strategy_type)} · ${String(baseline.algorithm_revision)}`}</p>
      <details><summary>{m.savedSnapshot}</summary><Parameters values={recordValue(baseline?.params)} /></details>
      <h3>{m.changes}</h3>{!changes.length ? <p className={styles.muted}>{m.noChanges}</p> : <div className={styles.tableScroll}><table className={styles.table}><thead><tr><th>{m.rules}</th><th>{m.rulesBefore}</th><th>{m.rulesAfter}</th></tr></thead><tbody>{changes.map(([key, value]) => <tr key={key}><th>{parameterName(key, locale)}</th><td>{parameterValue(key, before[key], locale)}</td><td>{parameterValue(key, value, locale)}</td></tr>)}</tbody></table></div>}
    </> : <><h3>{m.rules}</h3>{plan ? <><p>{plan.spec.hypothesis}</p><Parameters values={isAdaptiveResearchPlan(plan)?plan.spec.strategy_overrides:{}} /></> : <p className={styles.muted}>{m.noRules}</p>}</>}
  </section>;
}
