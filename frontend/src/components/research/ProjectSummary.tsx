import Link from 'next/link';
import {useI18n} from '@/i18n/provider';
import {projectMessages} from '@/i18n/messages/projects';
import type {ProjectSummary as Summary} from '@/types/research-projects';
import styles from '@/styles/Research.module.css';
export default function ProjectSummary({summary}:{summary:Summary|null}){
 const {locale}=useI18n(),m=projectMessages[locale];if(!summary)return <p>{m.noSummary}</p>;
 return <div className={styles.stack}><p>{m.revision} {summary.revision} · {new Date(summary.created_at).toLocaleString(locale)}</p>{summary.stale&&<p role='status'>{m.stale}</p>}{summary.unavailable_reason&&<p role='alert'>{m.unavailable}: {summary.unavailable_reason}</p>}{summary.content&&<>
 <h3>{m.findings}</h3>{summary.content.findings.map((f,i)=><article key={i}><p>{f.text}</p>{f.evidence_refs.map(uri=>{const [, , kind, identity]=uri.split('/');const prefix=kind==='research'?'/research':kind==='experiment'?'/research/experiments':kind==='backtest'?'/backtests':'/strategies';return <p className={styles.prose} key={uri}><Link href={`${prefix}/${identity}${kind==='research'?'?tab=conclusion':''}`}>{m.evidence} → {uri}</Link></p>;})}</article>)}
 {(['uncertainties','questions','next_steps'] as const).map(key=><section key={key}><h3>{m[key]}</h3><ul>{summary.content?.[key].map((value,i)=><li key={i}>{value}</li>)}</ul></section>)}<p>{m.coverage}: {summary.content.coverage_note}</p></>}</div>;
}
