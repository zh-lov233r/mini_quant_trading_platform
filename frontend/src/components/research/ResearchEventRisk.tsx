import Link from '@/components/workspace/WorkspaceLink';
import {useI18n} from '@/i18n/provider';
import {eventRiskMessages} from '@/i18n/messages/event-risk';
import type {EventRiskPolicy} from '@/types/event-risk';
import styles from '@/styles/Research.module.css';

export default function ResearchEventRisk({policy}: {policy?: EventRiskPolicy | null}) {
  const {locale} = useI18n(), m = eventRiskMessages[locale];
  return <section className={styles.stack} aria-label={m.policy}><h3>{m.policy}</h3><p><strong>{policy ? m.enabled : m.disabled}</strong></p>{policy && <><p>{m.policyNote}</p><p className={styles.muted}>{m.policyScope}</p><Link href="/event-risk">{m.title}</Link></>}</section>;
}
