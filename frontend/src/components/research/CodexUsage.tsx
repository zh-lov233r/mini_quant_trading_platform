import {useI18n} from '@/i18n/provider';
import {codexMessages} from '@/i18n/messages/codex';
import {readCodexUsage} from '@/utils/codex';
import styles from '@/styles/CodexChat.module.css';

export default function CodexUsage({usage}:{usage:Record<string,unknown>}){
 const {locale}=useI18n(),m=codexMessages[locale];
 const data=readCodexUsage(usage);
 const number=(value:number|null)=>value===null?'—':value.toLocaleString(locale);
 function metrics(values:typeof data.last){
  return <dl className={styles.usageGrid}>
   <div><dt>{m.tokenTotal}</dt><dd>{number(values.totalTokens)}</dd></div>
   <div><dt>{m.tokenInput}</dt><dd>{number(values.inputTokens)}</dd><dt className={styles.usageSub}>{m.tokenCached}</dt><dd className={styles.usageSubValue}>{number(values.cachedInputTokens)}</dd>{values.cacheWriteInputTokens!==null&&values.cacheWriteInputTokens>0&&<><dt className={styles.usageSub}>{m.tokenCacheWrite}</dt><dd className={styles.usageSubValue}>{number(values.cacheWriteInputTokens)}</dd></>}</div>
   <div><dt>{m.tokenOutput}</dt><dd>{number(values.outputTokens)}</dd><dt className={styles.usageSub}>{m.tokenReasoning}</dt><dd className={styles.usageSubValue}>{number(values.reasoningOutputTokens)}</dd></div>
  </dl>;
 }
 return <details className={styles.usage}>
  <summary><span>{m.usage}</span><strong>{number(data.last.totalTokens)} <small>tokens</small></strong><span className={styles.usageScope}>{m.usageLatest}</span></summary>
  {metrics(data.last)}
  <p className={styles.usageNote}>{m.usageParts}</p>
  <details className={styles.usageCumulative}><summary>{m.usageCumulative} · {number(data.total.totalTokens)} tokens</summary>{metrics(data.total)}</details>
  {data.contextWindow!==null&&<p className={styles.usageNote}>{m.contextWindow}: {number(data.contextWindow)} tokens</p>}
  <p className={styles.usageNote}>{m.usageNote}</p>
 </details>;
}
