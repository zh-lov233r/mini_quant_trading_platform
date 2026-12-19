import type {ResearchTokenUsage as Usage,TokenUsageBucket} from '@/types/codex';
import {useI18n} from '@/i18n/provider';
import {codexMessages} from '@/i18n/messages/codex';
import styles from '@/styles/Research.module.css';

export default function ResearchTokenUsage({usage}:{usage:Usage}) {
  const {locale}=useI18n();
  const m=codexMessages[locale];
  const count=(value:number|null)=>value===null?'—':value.toLocaleString(locale);
  const bucket=(label:string,value:TokenUsageBucket)=><div>
    <dt>{label}</dt><dd>{value.unknown_turns>0&&`${m.knownTokens} `}{count(value.total_tokens)} tokens
      {value.unknown_turns>0&&<> · {m.unknownTokenTurns}: {count(value.unknown_turns)}</>}
    </dd>
  </div>;
  return <details aria-label={m.topicTokenUsage}>
    <summary>{m.topicTokenUsage} · {usage.total.unknown_turns>0&&`${m.knownTokens} `}{count(usage.total.total_tokens)} tokens
      {usage.total.unknown_turns>0&&<> · {m.unknownTokenTurns}: {count(usage.total.unknown_turns)}</>}
    </summary>
    <dl>
      {bucket(m.automaticTokens,usage.automatic)}
      {bucket(m.manualTokens,usage.manual)}
      {bucket(m.topicTotalTokens,usage.total)}
      <div><dt>{m.autoTokenLimit}</dt><dd>{usage.max_auto_tokens===null?m.noTokenLimit:count(usage.max_auto_tokens)}</dd></div>
      {usage.max_auto_tokens!==null&&<>
        <div><dt>{m.remainingTokens}</dt><dd>{count(usage.remaining_tokens)}</dd></div>
        <div><dt>{m.overrunTokens}</dt><dd>{count(usage.overrun_tokens)}</dd></div>
      </>}
    </dl>
    <p className={styles.small}>{m.tokenBudgetHint}</p>
  </details>;
}
