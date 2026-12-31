import {useEffect,useRef,useState} from 'react';
import {useI18n} from '@/i18n/provider';
import {researchPersistenceMessages} from '@/i18n/messages/research-persistence';
import {saveResearchPlanPersistLevel} from '@/api/research-topics';
import {Button} from '@/components/workspace/Button';
import {SelectControl} from '@/components/workspace/SelectControl';
import type {AdaptiveResearchPlan,BatchSearch} from '@/types/research-topics';
import type {BacktestPersistLevel} from '@/types/backtest';
import styles from '@/styles/Research.module.css';

export default function ResearchPlanPersistence({plan,onSaved,onBusyChange,onDirtyChange,disabled=false}:{
 plan:AdaptiveResearchPlan;onSaved?:()=>Promise<unknown>;onBusyChange?:(busy:boolean)=>void;onDirtyChange?:(dirty:boolean)=>void;disabled?:boolean;
}){
 const {locale}=useI18n(),m=researchPersistenceMessages[locale],stored=plan.spec.persist_level??'summary';
 const [level,setLevel]=useState<BacktestPersistLevel>(stored),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const saved=plan.spec.batch_search??null, stats=plan.snapshot.batch_search;
 const [search,setSearch]=useState<BatchSearch|null>(saved);
 const [budget,setBudget]=useState(plan.spec.search_policy.maxTrials);
 const changed=JSON.stringify(search)!==JSON.stringify(saved)||budget!==plan.spec.search_policy.maxTrials;
 const dirty=changed||level!==stored;
 const revision=useRef(plan.id);
 const request=useRef({payload:'',key:''}),locked=useRef(false);
 useEffect(()=>{
  if(revision.current!==plan.id){
   revision.current=plan.id;
   setLevel(stored);setSearch(saved);setBudget(plan.spec.search_policy.maxTrials);setError('');
  }
 },[plan.id,stored,saved,plan.spec.search_policy.maxTrials]);
 useEffect(()=>{onDirtyChange?.(dirty);},[dirty,onDirtyChange]);
 const artifact=Boolean(plan.spec.runtime_artifact_id);
 const editable=!artifact&&!plan.approved_at&&!!onSaved;
 const labels={summary:m.summary,trades:m.trades,full:m.full};
 const notes={summary:m.summaryNote,trades:m.tradesNote,full:m.fullNote};
 async function save(){
  if(!editable||disabled||locked.current||!dirty)return;
  locked.current=true;setBusy(true);onBusyChange?.(true);setError('');
  const payload=JSON.stringify([plan.id,level,search,budget]);
  if(request.current.payload!==payload)request.current={payload,key:crypto.randomUUID()};
  try{await saveResearchPlanPersistLevel(plan.topic_id,plan.id,level,request.current.key,changed?{batch_search:search,max_trials:budget}:undefined);await onSaved?.();}
  catch(err){setError(err instanceof Error?err.message:String(err));}
  finally{locked.current=false;setBusy(false);onBusyChange?.(false);}
 }
 const outcomes:Record<string,string>=m.verification;
 const status=plan.auto_verification_status??'waiting';
 const auto=plan.snapshot.auto_verify&&<p>{m.approvedVerification} · {outcomes[status]??m.blocked+' ('+status+')'}</p>;
 if(artifact)return <section className={styles.stack} aria-label={m.title}><h3>{m.title}</h3><p>{m.artifact}</p>{auto}</section>;
 return <section className={styles.stack} aria-label={m.title}><h3>{m.title}</h3>
  {auto}
  <fieldset disabled={disabled||busy||!editable}>
   <legend>{m.mode}</legend>
   {editable?<select aria-label={m.mode} value={search?.mode??'manual'} onChange={e=>setSearch(e.target.value==='gpu'?{mode:'gpu',top_k:5,rerank_factor:8,min_events:10,max_prefix_calls:10000}:e.target.value==='exact'?{mode:'exact'}:null)}>
    <option value="manual">{m.manual}</option><option value="exact">{m.exact}</option><option value="gpu">{m.gpu}</option>
   </select>:<strong>{m[search?.mode??'manual']}</strong>}
   {search&&<><p>{m.grid}</p><label>{m.limit} <input type="number" min={4} max={10010} value={budget} onChange={e=>setBudget(Number(e.target.value))}/></label></>}
   {search?.mode==='exact'&&<>
    <label>{m.exactBackend} <select value={search.backend??'auto'} onChange={e=>{
     const backend=e.target.value;
     if(backend==='auto'||backend==='cpu'||backend==='verify')setSearch({mode:'exact',backend});
    }}>
     <option value="auto">{m.autoBackend}</option><option value="cpu">CPU</option><option value="verify">{m.checkBackend}</option>
    </select></label>
    <p>{search.backend==='verify'?m.checkNote:search.backend==='cpu'?m.cpuNote:m.autoNote}</p>
   </>}
   {search?.mode==='gpu'&&<><p>{m.gpuNote}</p>
    {search.top_k>=4&&(search.rerank_factor??8)>1&&<p>{plan.spec.strategy_type==='mean_reversion'?m.reversionReview:m.windowReview}</p>}
    {([['top_k',m.top],['rerank_factor',m.factor],['min_events',m.min],['max_prefix_calls',m.calls]] as const).map(([field,label])=>
    <label key={field}>{label} <input type="number" min={1} max={field==='top_k'?1000:field==='rerank_factor'?10:1000000} value={search[field]??8} onChange={e=>setSearch({...search,[field]:Number(e.target.value)})}/></label>)}</>}
   {!changed&&stats&&<p>{plan.snapshot.preflight?.market} · {m.total} {stats.total} · {m.valid} {stats.valid} · {m.invalid} {stats.invalid} · {m.duplicates} {stats.duplicates} · {m.formal} {stats.formal}</p>}
  </fieldset>
  {editable?<SelectControl aria-label={m.title} value={level} disabled={disabled||busy} options={(['summary','trades','full'] as const).map(value=>({value,label:labels[value]}))} onValueChange={value=>{if(value==='summary'||value==='trades'||value==='full'){setLevel(value);}}}/>:<p><strong>{labels[stored]}</strong></p>}
  <p>{notes[editable?level:stored]}</p><p className={styles.small}>{m.behavior}</p>
  {editable?<><p className={styles.small}>{m.proposal}</p><Button type='button' disabled={disabled||busy||!dirty} onClick={()=>void save()}>{busy?m.saving:m.save}</Button></>:plan.approved_at&&<p className={styles.small}>{m.frozen}</p>}
  {error&&<p role='alert' className={styles.error}>{error}</p>}
 </section>;
}
