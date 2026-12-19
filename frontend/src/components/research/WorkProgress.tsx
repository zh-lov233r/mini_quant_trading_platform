import surface from "./WorkProgress.module.css";
import {useI18n} from '@/i18n/provider';
import {flowMessages,aiLabel} from '@/i18n/messages/workbench';
import type {RoundProgress, WorkspaceSummary} from '@/types/research-topics';
import styles from '@/styles/Research.module.css';
export default function WorkProgress({summary,round=summary.round_progress}:{summary:WorkspaceSummary;round?:RoundProgress|null}) {
 const {locale}=useI18n(),m=flowMessages[locale];
 return <div className={styles.stack}><div className={styles.contextBar}><span>{m.ai}: {aiLabel(summary.ai_state,locale)}</span><span>{summary.needs_attention?m.action:summary.progressing?m.noAction:''}</span></div>{round&&<section><h3>{m.currentRound} · R{round.ordinal}</h3><p>{m.total}: {round.total}</p><progress aria-label={m.currentRound} max={Math.max(1,round.total)} value={round.completed+round.failed+round.cancelled} className={surface.surface1}/><dl className={styles.metrics}>{(['queued','running','completed','failed','cancelled'] as const).map(key=><div key={key}><dt>{m[key]}</dt><dd>{round[key]}</dd></div>)}</dl></section>}{summary.block_reason&&<p className={styles.error} role='alert'>{summary.block_reason}</p>}</div>;
}
