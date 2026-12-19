import {useCallback,useState} from 'react';
import {Button} from '@/components/workspace/Button';
import {getKnowledgeConfig,saveKnowledgeConfig} from '@/api/knowledge';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import {knowledgeMessages} from '@/i18n/messages/knowledge';
import type {ExtractionConfig,KnowledgeConfiguration} from '@/types/knowledge';
import styles from '@/styles/Research.module.css';
import {knowledgeBlockReason} from '@/utils/knowledge';

function ConfigForm({initial,onSave}:{initial:ExtractionConfig|null;onSave:(value:ExtractionConfig)=>Promise<unknown>}){
 const {locale}=useI18n(),m=knowledgeMessages[locale];
 const [value,setValue]=useState<ExtractionConfig>(initial??{model:'',effort:'medium',max_auto_tokens:100000,max_auto_turns:20,timeout_seconds:600}),[busy,setBusy]=useState(false),[error,setError]=useState('');
 return <form className={styles.stack} onSubmit={async e=>{e.preventDefault();setBusy(true);setError('');try{await onSave(value);}catch(err){setError(String(err));}finally{setBusy(false);}}}>
 <label className={styles.label}>{m.model}<input className={styles.searchInput} maxLength={128} required value={value.model} onChange={e=>setValue({...value,model:e.target.value})}/></label>
 <label className={styles.label}>{m.effort}<input className={styles.searchInput} maxLength={24} required value={value.effort} onChange={e=>setValue({...value,effort:e.target.value})}/></label>
 {(['max_auto_tokens','max_auto_turns','timeout_seconds'] as const).map(key=><label className={styles.label} key={key}>{key==='max_auto_tokens'?m.maxTokens:key==='max_auto_turns'?m.maxTurns:m.timeout}<input className={styles.searchInput} type='number' required min={key==='timeout_seconds'?60:1} max={key==='max_auto_tokens'?Number.MAX_SAFE_INTEGER:key==='max_auto_turns'?10000:86400} step={1} value={value[key]} onChange={e=>setValue({...value,[key]:Number(e.target.value)})}/></label>)}
 <p className={styles.muted}>{locale==='zh-CN'?'Token 预算累计计算全平台资料与历史研究的自动提炼用量；调用次数上限按单个作业计算；超时按每次模型调用计算。表单仅在保存后生效。':'The token budget covers cumulative automatic extraction across global documents and historical research. The call limit applies to each job; timeout applies to each model call. These values take effect only after saving.'}</p>
 {error&&<p role='alert'>{error}</p>}<Button type='submit' variant='primary' disabled={busy}>{m.configure}</Button>
 </form>;
}
export function KnowledgeBudget({value}:{value:KnowledgeConfiguration}){
 const {locale}=useI18n(),m=knowledgeMessages[locale];
 const cap=value.config?.max_auto_tokens;
 return <div><p>{m.knownTokens}: {value.usage.total_tokens.toLocaleString(locale)} / {cap?.toLocaleString(locale)??'—'} · {m.unknownUsage}: {value.usage.unknown_turns}</p>{cap!==undefined&&<p>{locale==='zh-CN'?'剩余 / 超额':'Remaining / overrun'}: {value.usage.unknown_turns?'—':Math.max(0,cap-value.usage.total_tokens).toLocaleString(locale)} / {value.usage.unknown_turns?'—':Math.max(0,value.usage.total_tokens-cap).toLocaleString(locale)}</p>}{!value.configured&&<p role='status'>{m.notConfigured}</p>}{value.block_reason&&<p role='status'>{knowledgeBlockReason(value.block_reason,locale)}</p>}</div>;
}
export default function KnowledgeSettings(){
 const {locale}=useI18n(),m=knowledgeMessages[locale];
 const query=useResearchQuery(useCallback(()=>getKnowledgeConfig(),[]),()=>true);
 return <section className={styles.stack}><h2>{m.config}</h2>{query.error&&<p role='alert'>{query.error}</p>}{query.loading&&!query.data&&<p role='status'>{m.loading}</p>}{query.data&&<><KnowledgeBudget value={query.data}/><ConfigForm key={JSON.stringify(query.data.config)} initial={query.data.config} onSave={async value=>{await saveKnowledgeConfig(value);await query.refresh();}}/></>}<Button onClick={()=>void query.refresh()}>{m.retry}</Button></section>;
}
