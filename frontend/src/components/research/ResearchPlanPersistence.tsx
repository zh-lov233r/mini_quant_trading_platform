import {useEffect,useRef,useState} from 'react';
import {useI18n} from '@/i18n/provider';
import {researchPersistenceMessages} from '@/i18n/messages/research-persistence';
import {saveResearchPlanPersistLevel} from '@/api/research-topics';
import {Button} from '@/components/workspace/Button';
import {SelectControl} from '@/components/workspace/SelectControl';
import type {AdaptiveResearchPlan} from '@/types/research-topics';
import type {BacktestPersistLevel} from '@/types/backtest';
import styles from '@/styles/Research.module.css';

export default function ResearchPlanPersistence({plan,onSaved,onBusyChange,onDirtyChange,disabled=false}:{
 plan:AdaptiveResearchPlan;onSaved?:()=>Promise<unknown>;onBusyChange?:(busy:boolean)=>void;onDirtyChange?:(dirty:boolean)=>void;disabled?:boolean;
}){
 const {locale}=useI18n(),m=researchPersistenceMessages[locale],stored=plan.spec.persist_level??'summary';
 const [level,setLevel]=useState<BacktestPersistLevel>(stored),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const request=useRef({payload:'',key:''}),locked=useRef(false);
 useEffect(()=>{setLevel(stored);setError('');onDirtyChange?.(false);},[plan.id,stored,onDirtyChange]);
 const artifact=Boolean(plan.spec.runtime_artifact_id);
 const editable=!artifact&&!plan.approved_at&&!!onSaved;
 const labels={summary:m.summary,trades:m.trades,full:m.full};
 const notes={summary:m.summaryNote,trades:m.tradesNote,full:m.fullNote};
 async function save(){
  if(!editable||disabled||locked.current||level===stored)return;
  locked.current=true;setBusy(true);onBusyChange?.(true);setError('');
  const payload=`${plan.id}:${level}`;
  if(request.current.payload!==payload)request.current={payload,key:crypto.randomUUID()};
  try{await saveResearchPlanPersistLevel(plan.topic_id,plan.id,level,request.current.key);await onSaved?.();}
  catch(err){setError(err instanceof Error?err.message:String(err));}
  finally{locked.current=false;setBusy(false);onBusyChange?.(false);}
 }
 if(artifact)return <section className={styles.stack} aria-label={m.title}><h3>{m.title}</h3><p>{m.artifact}</p></section>;
 return <section className={styles.stack} aria-label={m.title}><h3>{m.title}</h3>
  {editable?<SelectControl aria-label={m.title} value={level} disabled={disabled||busy} options={(['summary','trades','full'] as const).map(value=>({value,label:labels[value]}))} onValueChange={value=>{if(value==='summary'||value==='trades'||value==='full'){setLevel(value);onDirtyChange?.(value!==stored);}}}/>:<p><strong>{labels[stored]}</strong></p>}
  <p>{notes[editable?level:stored]}</p><p className={styles.small}>{m.behavior}</p>
  {editable?<><p className={styles.small}>{m.proposal}</p><Button type='button' disabled={disabled||busy||level===stored} onClick={()=>void save()}>{busy?m.saving:m.save}</Button></>:plan.approved_at&&<p className={styles.small}>{m.frozen}</p>}
  {error&&<p role='alert' className={styles.error}>{error}</p>}
 </section>;
}
