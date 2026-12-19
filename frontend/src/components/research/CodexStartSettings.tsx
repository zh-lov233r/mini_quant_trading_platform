import { useWorkspaceActive } from "@/components/workspace/WorkspaceTabContext";
import {useCallback,useEffect,useState} from 'react';
import {Button} from '@/components/workspace/Button';
import {SelectControl} from '@/components/workspace/SelectControl';
import {getCodexStatus,commandCodex,getCodexCommand} from '@/api/codex';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import {codexMessages} from '@/i18n/messages/codex';
import {researchStartMessages} from '@/i18n/messages/research-start';
import {selectEffort} from '@/utils/codex';
import type {ConfigurationInput} from '@/types/codex';
import styles from '@/styles/Research.module.css';
import chat from '@/styles/CodexChat.module.css';

export default function CodexStartSettings({onChange,disabled,storageKey,onModalitiesChange}:{onModalitiesChange?:(modalities:string[]|undefined)=>void;storageKey:string;onChange:(configuration:ConfigurationInput|null)=>void;disabled:boolean}){
 const workspaceActive=useWorkspaceActive();
 const {locale}=useI18n(),m=codexMessages[locale],g=researchStartMessages[locale];
 const query=useResearchQuery(useCallback(()=>getCodexStatus(),[]),()=>false);
 const [model,setModel]=useState(''),[effort,setEffort]=useState(''),[timeout,setTimeout]=useState<number|null>(null),[maxTokens,setMaxTokens]=useState<number|null>(null),[command,setCommand]=useState(''),[loginUrl,setLoginUrl]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false),[changed,setChanged]=useState(false),[restored,setRestored]=useState(false);
 const status=query.data,models=status?.models,selected=models?.find(item=>item.model===model);
 const valid=!query.error&&!!status?.available&&!!status.authenticated&&!!selected?.supportedReasoningEfforts.some(item=>item.reasoningEffort===effort)&&(maxTokens===null||Number.isSafeInteger(maxTokens)&&maxTokens>0)&&(timeout===null||Number.isInteger(timeout)&&timeout>=60&&timeout<=3600);
 const refresh=query.refresh;
 useEffect(()=>{onModalitiesChange?.(selected?.inputModalities);},[selected?.inputModalities,onModalitiesChange]);
 useEffect(()=>{const saved=sessionStorage.getItem(`${storageKey}:config`);if(saved){try{const value=JSON.parse(saved) as ConfigurationInput;if(typeof value.model==='string'&&typeof value.effort==='string'){setModel(value.model);setEffort(value.effort);setTimeout(value.timeout_seconds);setMaxTokens(value.max_auto_tokens??null);}}catch{sessionStorage.removeItem(`${storageKey}:config`);}}setRestored(true);},[storageKey]);
 useEffect(()=>{if(!restored||model)return;const initial=models?.find(item=>item.isDefault);if(initial){setModel(initial.model);setEffort(initial.defaultReasoningEffort);}},[models,model,restored]);
 useEffect(()=>{if(!restored)return;sessionStorage.setItem(`${storageKey}:config`,JSON.stringify({model,effort,max_auto_turns:5,max_auto_tokens:maxTokens,timeout_seconds:timeout}));onChange(valid?{model,effort,max_auto_turns:5,max_auto_tokens:maxTokens,timeout_seconds:timeout}:null);},[valid,model,effort,timeout,maxTokens,onChange,storageKey,restored]);
 useEffect(()=>{if(!workspaceActive||!command)return;let disposed=false;const timer=window.setInterval(()=>{void getCodexCommand(command).then(value=>{if(disposed||['queued','running'].includes(value.status))return;setCommand('');if(value.result?.authUrl)setLoginUrl(value.result.authUrl);if(value.status==='failed')setError(value.result?.error_code||m.unknown);void refresh();}).catch(e=>{if(!disposed){setError(String(e));setCommand('');}});},1000);return()=>{disposed=true;clearInterval(timer);};},[command,refresh,m.unknown,workspaceActive]);
 useEffect(()=>{if(status?.authenticated)setLoginUrl('');},[status?.authenticated]);
 async function account(action:'login'|'logout'|'refresh'){setBusy(true);setError('');try{const result=await commandCodex(action);setCommand(result.id);}catch(e){setError(String(e));}finally{setBusy(false);}}
 return <section className={chat.startSettings} aria-label={g.readiness}>
  <div className={chat.modelBar}>
   <label>{m.model}<SelectControl density='compact' aria-label={m.model} disabled={disabled} value={model} placeholder={m.unknown} invalid={!!model&&!selected} options={[...(!selected&&model?[{value:model,label:model,disabled:true}]:[]),...(models||[]).map(item=>({value:item.model,label:item.displayName}))]} onValueChange={value=>{const next=models?.find(item=>item.model===value);if(!next)return;const nextEffort=selectEffort(next,effort);setChanged(nextEffort!==effort);setModel(value);setEffort(nextEffort);}}/></label>
   <label>{m.effort}<SelectControl density='compact' aria-label={m.effort} disabled={disabled} value={effort} placeholder={m.unknown} options={(selected?.supportedReasoningEfforts||[]).map(item=>({value:item.reasoningEffort,label:item.reasoningEffort}))} onValueChange={setEffort}/></label>
   <details className={chat.settingsMenu}>
    <summary>{locale==='zh-CN'?'设置':'Settings'} · {timeout===null?m.noTimeout:`${timeout}s`}</summary>
    <div className={chat.settingsBody}>
     <p>{status?.account?.email} {status?.account?.planType}</p>
     <div className={styles.toolbar}><Button disabled={disabled||busy||!!command||!status?.available} onClick={()=>void account(status?.authenticated?'logout':'login')}>{status?.authenticated?m.logout:m.login}</Button><Button disabled={disabled||busy||!!command} onClick={()=>{if(status?.available)void account('refresh');else void refresh();}}>{m.refreshAccount}</Button></div>
     <label>{m.autoTokenLimit}<input type='number' disabled={disabled} min={1} max={Number.MAX_SAFE_INTEGER} step={1} value={maxTokens??''} placeholder={m.noTokenLimit} onChange={e=>setMaxTokens(e.target.value===''?null:Number(e.target.value))}/></label><p className={styles.small}>{m.tokenBudgetHint}</p><label>{m.timeout}<input type='number' disabled={disabled} min={60} max={3600} value={timeout??''} placeholder={m.noTimeout} onChange={e=>setTimeout(e.target.value===''?null:Number(e.target.value))}/></label><p className={styles.small}>{m.timeoutHint}</p>
    </div>
   </details>
  </div>
  <span role='status' className={chat.readiness} data-ready={valid}>{query.error?g.unavailable:!status?m.loading:!status.available?m.offline:!status.authenticated?g.loginRequired:valid?g.ready:g.modelUnavailable}</span>
  {!valid&&(status||query.error)&&<Button variant='ghost' disabled={disabled||busy||!!command} onClick={()=>void (!status?.available||status.authenticated?refresh():account('login'))}>{!status?.authenticated&&status?.available?m.login:m.refreshAccount}</Button>}
  {(error||query.error)&&<p role='alert' className={styles.error}>{error||query.error}</p>}
  {loginUrl&&<p><a href={loginUrl} target='_blank' rel='noopener noreferrer'>{m.loginLink}</a> · {m.loginWaiting}</p>}
  {changed&&<p role='status'>{m.changed}</p>}
 </section>;
}
