import { useCallback, useRef, useState } from 'react';
import { getCodexStatus } from '@/api/codex';
import { listStockBaskets } from '@/api/stock-baskets';
import { saveEngineeringSpec } from '@/api/research-engineering';
import { useResearchQuery } from '@/hooks/useResearchQuery';
import { useI18n } from '@/i18n/provider';
import { engineeringMessages } from '@/i18n/messages/research-engineering';
import { SelectControl } from '@/components/workspace/SelectControl';
import { SearchableSelect } from '@/components/workspace/SearchableSelect';
import { Button } from '@/components/workspace/Button';
import { selectEffort } from '@/utils/codex';
import {isAdaptiveResearchPlan} from '@/types/research-topics';
import type { ResearchPlan } from '@/types/research-topics';
import type { EngineeringPreparation } from '@/types/research-engineering';
import type { ChatState } from '@/types/codex';
import StudyPlanReview from './StudyPlanReview';
import styles from '@/styles/Research.module.css';

function jsonObject(text: string, message: string): Record<string, unknown> {
  const value: unknown = JSON.parse(text);
  if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new Error(message);
  return value as Record<string, unknown>;
}

export default function EngineeringForm({topicId, question, plan, preparation, chat, baselineId, onSaved}: {topicId:string;question:string;plan:ResearchPlan|null;baselineId:string|null;preparation:EngineeringPreparation;chat:ChatState|null;onSaved:()=>Promise<unknown>}) {
  const {locale} = useI18n(), m = engineeringMessages[locale], zh = locale === 'zh-CN';
  const adaptivePlan=plan&&isAdaptiveResearchPlan(plan)?plan:null;
  const [name,setName] = useState(adaptivePlan?.spec.name || question.slice(0,128)), [algorithm,setAlgorithm] = useState(''), [rules,setRules] = useState(question), [criteria,setCriteria] = useState('');
  const [model,setModel] = useState(chat?.config?.model || ''), [effort,setEffort] = useState(chat?.config?.effort || '');
  const [basket,setBasket] = useState(adaptivePlan?.spec.basket_id || '');
  const [dates,setDates] = useState({inStart:adaptivePlan?.spec.in_sample.startDate || '',inEnd:adaptivePlan?.spec.in_sample.endDate || '',outStart:adaptivePlan?.spec.out_of_sample.startDate || '',outEnd:adaptivePlan?.spec.out_of_sample.endDate || '',holdStart:adaptivePlan?.spec.sealed_holdout?.startDate || '',holdEnd:adaptivePlan?.spec.sealed_holdout?.endDate || ''});
  const [limits,setLimits] = useState({turns:8,builds:5,duration:7200,trials:adaptivePlan?.spec.search_policy.maxTrials || 20,rounds:adaptivePlan?.spec.search_policy.maxRounds || 3,cash:adaptivePlan?.spec.initial_cash || 100000});
  const [timeout,setTimeout] = useState(''), [benchmark,setBenchmark] = useState(adaptivePlan?.spec.benchmark_symbol || '');
  const [params,setParams] = useState(JSON.stringify(adaptivePlan?.spec.strategy_overrides || {},null,2)), [space,setSpace] = useState(JSON.stringify(adaptivePlan?.spec.parameter_space || {},null,2));
  const [contract,setContract] = useState(''), [features,setFeatures] = useState<string[]>([]);
  const [costs,setCosts] = useState(JSON.stringify(adaptivePlan?.spec.cost_scenarios || [{name:'base',slippageBps:1,commissionBps:0,commissionMin:0},{name:'stress',slippageBps:5,commissionBps:0,commissionMin:0}],null,2));
  const [busy,setBusy] = useState(false), [error,setError] = useState(''); const request = useRef({payload:'',key:''}), locked = useRef(false);
  const fetcher = useCallback(async()=>{const [status,baskets]=await Promise.all([getCodexStatus(),listStockBaskets()]);return {status,baskets};},[]);
  const query = useResearchQuery(fetcher,()=>true);
  const selectedModel = query.data?.status.models?.find(item=>item.model === model);
  const input = (value:string,onChange:(value:string)=>void,maxLength:number,required=true) => <input className={`${styles.input} ${styles.search}`} value={value} disabled={busy} required={required} maxLength={maxLength} onChange={e=>onChange(e.target.value)} />;
  return <form className={styles.stack} onSubmit={async event=>{
    event.preventDefault();if(locked.current)return;locked.current=true;setBusy(true);setError('');
    try {
      if(!selectedModel || !selectedModel.supportedReasoningEfforts.some(item=>item.reasoningEffort===effort)) throw new Error(m.unavailable);
      const overrides=jsonObject(params,m.invalidObject), rawSpace=jsonObject(space,m.invalidObject), parameterContract=jsonObject(contract,m.invalidObject);
      const parameterSpace: Record<string,(number|boolean|string)[]> = {};
      for(const [key,values] of Object.entries(rawSpace)) {if(!Array.isArray(values) || !values.length || values.some(value=>!['number','boolean','string'].includes(typeof value))) throw new Error(m.parameterNote);parameterSpace[key]=values;}
      const rawCosts:unknown=JSON.parse(costs);if(!Array.isArray(rawCosts))throw new Error(m.invalidCosts);
      const scenarios=rawCosts.map(item=>{if(!item || typeof item!=='object' || typeof item.name!=='string' || ['slippageBps','commissionBps','commissionMin'].some(key=>typeof item[key]!=='number'))throw new Error(m.invalidCosts);return {name:String(item.name),slippageBps:Number(item.slippageBps),commissionBps:Number(item.commissionBps),commissionMin:Number(item.commissionMin)};});
      const spec={name:name.trim(),strategy_type:algorithm.trim(),rules:rules.trim(),acceptance_criteria:criteria.split('\n').map(s=>s.trim()).filter(Boolean),base_commit:preparation.base_commit,allowed_paths:preparation.allowed_paths,parameter_contract:parameterContract,required_features:features,model,effort,max_turns:limits.turns,max_builds:limits.builds,max_duration_seconds:limits.duration,turn_timeout_seconds:timeout ? Number(timeout) : null,
        research_plan:plan&&!isAdaptiveResearchPlan(plan)?plan.spec:{name:name.trim(),hypothesis:question.slice(0,2000),strategy_type:algorithm.trim(),strategy_id:baselineId,strategy_overrides:overrides,basket_id:basket,universe_policy:null,in_sample:{startDate:dates.inStart,endDate:dates.inEnd},out_of_sample:{startDate:dates.outStart,endDate:dates.outEnd},sealed_holdout:dates.holdStart ? {startDate:dates.holdStart,endDate:dates.holdEnd} : null,initial_cash:limits.cash,benchmark_symbol:benchmark.trim() || null,cost_scenarios:scenarios,parameter_space:parameterSpace,initial_candidates:[{overrides:{}}],search_policy:{maxRounds:limits.rounds,maxTrials:limits.trials,objectives:[{metric:'oos_total_return',direction:'maximize'},{metric:'oos_max_drawdown',direction:'maximize'}]},stop_policy:{}}};
      const payload=JSON.stringify(spec);if(request.current.payload!==payload)request.current={payload,key:crypto.randomUUID()};
      await saveEngineeringSpec(topicId,spec,request.current.key);await onSaved();
    } catch(err){setError(err instanceof Error?err.message:String(err));} finally{locked.current=false;setBusy(false);}
  }}>
    <p>{m.intro}</p><label className={styles.label}>{m.name}{input(name,setName,128)}</label><label className={styles.label}>{m.algorithm}<input className={`${styles.input} ${styles.search}`} required pattern='[a-z][a-z0-9_]{0,63}' value={algorithm} onChange={e=>setAlgorithm(e.target.value)} /></label>
    <label className={styles.label}>{m.rules}<textarea aria-label={m.rules} className={styles.input} required minLength={20} maxLength={20000} value={rules} onChange={e=>setRules(e.target.value)} /></label><label className={styles.label}>{m.criteria}<textarea aria-label={m.criteria} className={styles.input} required value={criteria} onChange={e=>setCriteria(e.target.value)} /></label>
    <div className={styles.previewGrid}><label className={styles.label}>{m.model}<SelectControl aria-label={m.model} value={model} options={[{value:'',label:m.chooseModel},...(query.data?.status.models || []).map(item=>({value:item.model,label:item.displayName}))]} onValueChange={value=>{setModel(value);const item=query.data?.status.models?.find(item=>item.model===value);setEffort(item?selectEffort(item,effort):'');}} /></label><label className={styles.label}>{m.effort}<SelectControl aria-label={m.effort} value={effort} options={selectedModel?.supportedReasoningEfforts.map(item=>({value:item.reasoningEffort,label:item.reasoningEffort})) || []} onValueChange={setEffort} /></label></div>
    <h3>{m.budget}</h3><div className={styles.previewGrid}>{(['turns','builds','duration'] as const).map(key=><label className={styles.label} key={key}>{m[key]}<input className={`${styles.input} ${styles.search}`} type='number' required min={key==='duration'?60:1} max={key==='turns'?30:key==='builds'?20:86400} value={limits[key]} onChange={e=>setLimits({...limits,[key]:Number(e.target.value)})} /></label>)}<label className={styles.label}>{zh?'单次调用超时（秒，留空不限）':'Single call timeout (seconds; blank means unlimited)'}<input className={`${styles.input} ${styles.search}`} type='number' min={30} max={86400} value={timeout} onChange={e=>setTimeout(e.target.value)} /></label></div>
    <h3>{m.plan}</h3>{plan&&!isAdaptiveResearchPlan(plan)?<StudyPlanReview plan={plan}/>:<><SearchableSelect value={basket} ariaLabel={m.basket} placeholder={m.basket} searchPlaceholder={m.basket} emptyText='—' options={(query.data?.baskets || []).map(item=>({value:item.id,label:item.name}))} onValueChange={setBasket} />
    <div className={styles.previewGrid}>{(Object.keys(dates) as (keyof typeof dates)[]).map(key=><label className={styles.label} key={key}>{m[key]}<input className={`${styles.input} ${styles.search}`} type='date' required={key!=='holdStart' && (key!=='holdEnd' || !!dates.holdStart)} value={dates[key]} onChange={e=>setDates({...dates,[key]:e.target.value})} /></label>)}{(['trials','rounds','cash'] as const).map(key=><label className={styles.label} key={key}>{m[key]}<input className={`${styles.input} ${styles.search}`} type='number' required min={1} value={limits[key]} onChange={e=>setLimits({...limits,[key]:Number(e.target.value)})}/></label>)}<label className={styles.label}>{m.benchmark}{input(benchmark,setBenchmark,32,false)}</label></div>
    </>}<h3>{zh?'参数契约与数据需求':'Parameter contract and data requirements'}</h3><label className={styles.label}>{zh?'参数 JSON Schema':'Parameter JSON Schema'}<textarea aria-label={zh?'参数 JSON Schema':'Parameter JSON Schema'} className={styles.input} required value={contract} placeholder='{"type":"object","properties":{…}}' onChange={e=>setContract(e.target.value)} /></label><fieldset><legend>{zh?'允许读取的特征':'Approved features'}</legend><div className={styles.toolbar}>{preparation.supported_features.map(feature=><label key={feature}><input type='checkbox' checked={features.includes(feature)} onChange={e=>setFeatures(e.target.checked?[...features,feature]:features.filter(value=>value!==feature))}/>{feature}</label>)}</div></fieldset>
    {(!plan||isAdaptiveResearchPlan(plan))&&<details open><summary>{m.advanced}</summary><p>{m.parameterNote}</p>{[{label:m.params,value:params,set:setParams},{label:m.space,value:space,set:setSpace},{label:m.costs,value:costs,set:setCosts}].map(item=><label className={styles.label} key={item.label}>{item.label}<textarea aria-label={item.label} className={styles.input} required value={item.value} onChange={e=>item.set(e.target.value)} /></label>)}</details>}
    <p className={styles.small}>{m.base}: {preparation.base_commit}</p><p className={styles.small}>{preparation.allowed_paths.join(' · ')}</p>
    {(error||query.error)&&<p role='alert' className={styles.error}>{error||query.error}</p>}<Button type='submit' variant='primary' disabled={busy || (!plan||isAdaptiveResearchPlan(plan))&&!basket || !features.length || !selectedModel}>{m.save}</Button>
  </form>;
}
