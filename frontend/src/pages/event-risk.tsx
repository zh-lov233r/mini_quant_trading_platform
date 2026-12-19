import {useState} from 'react';
import AppShell from '@/components/AppShell';
import {Button} from '@/components/workspace/Button';
import {useI18n} from '@/i18n/provider';
import {eventRiskMessages} from '@/i18n/messages/event-risk';
import EventRegistry from '@/components/event-risk/EventRegistry';
import EventCoverage, {CoverageCheck} from '@/components/event-risk/EventCoverage';
import styles from '@/styles/Research.module.css';

export default function EventRiskPage() {
  const {locale} = useI18n(), m = eventRiskMessages[locale];
  const [tab, setTab] = useState<'events' | 'coverage' | 'check'>('events');
  return <AppShell title={m.title} subtitle={m.subtitle}><div className={styles.stack}><nav className={styles.tabs} aria-label={m.title}>{(['events', 'coverage', 'check'] as const).map(value => <Button key={value} variant={value === tab ? "primary" : "secondary"} aria-pressed={value === tab} onClick={() => setTab(value)}>{m[value]}</Button>)}</nav>
    {tab === 'events' && <EventRegistry/>}{tab === 'coverage' && <EventCoverage/>}{tab === 'check' && <CoverageCheck/>}
    <details className={styles.panel}><summary>{m.policy}</summary><p>{m.policyNote}</p><p className={styles.muted}>{m.policyScope}</p></details>
  </div></AppShell>;
}
