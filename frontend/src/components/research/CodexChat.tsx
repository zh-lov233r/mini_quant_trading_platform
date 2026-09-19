import DiscussionDock from './DiscussionDock';
import Link from 'next/link';
import CodexUsage from './CodexUsage';
import {SelectControl} from '@/components/workspace/SelectControl';
import {useCallback,useEffect,useRef,useState} from 'react';
import {useI18n} from '@/i18n/provider';
import {codexMessages} from '@/i18n/messages/codex';
import {getCodexStatus,getChatState,getChatMessages,configureCodex,sendCodexMessage,controlCodex,commandCodex,getCodexCommand,type ChatKind} from '@/api/codex';
import {API_BASE} from '@/api/client';
import {browserSession} from '@/api/research-browser';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {selectEffort} from '@/utils/codex';
import type {ChatState,CodexTurn} from '@/types/codex';
import styles from '@/styles/Research.module.css';
import chatStyles from '@/styles/CodexChat.module.css';

function ResearchText({text}:{text:string}) {
 const pieces=text.split(/(quant:\/\/(?:experiment|backtest|strategy|research)\/[a-f0-9-]{36}(?:\/summary)?)/g);
 return <p className={styles.prose}>{pieces.map((piece,index)=>{const match=/^quant:\/\/(experiment|backtest|strategy|research)\/([a-f0-9-]{36})/.exec(piece);if(!match)return piece;const prefix={experiment:'/research/experiments',backtest:'/backtests',strategy:'/strategies',research:'/research'}[match[1]];return <Link key={index} href={`${prefix}/${match[2]}`}>{piece}</Link>;})}</p>;
}

export function CodexApprovalSummary({state}:{state:ChatState|null}) {
 const {locale}=useI18n();const m=codexMessages[locale],config=state?.config;
 if(!config)return <p>{m.configMissing}</p>;
 return <div><p>{m.approveNote}</p><p>{config.model} · {config.effort} · v{config.revision}</p><p>{m.autoBudget}: {config.max_auto_turns} · {m.timeout}: {config.timeout_seconds}</p></div>;
}

export default function CodexChat({topicId,kind='topics',disabled=false,dock=false,expanded,onExpandedChange,onState,onResearchChange}:{topicId:string;kind?:ChatKind;disabled?:boolean;dock?:boolean;expanded:boolean;onExpandedChange:(open:boolean)=>void;onState:(state:ChatState|null)=>void;onResearchChange:()=>void}) {
 const {locale}=useI18n();const m=codexMessages[locale];
 const [offset,setOffset]=useState(0),[model,setModel]=useState(''),[effort,setEffort]=useState(''),[maxTurns,setMaxTurns]=useState(5),[timeout,setTimeoutSeconds]=useState(900),[text,setText]=useState(''),[error,setError]=useState(''),[notice,setNotice]=useState<''|'saved'|'changed'>(''),[busy,setBusy]=useState(false),[loginUrl,setLoginUrl]=useState(''),[commandId,setCommandId]=useState(''),[turns,setTurns]=useState<CodexTurn[]>([]),[switching,setSwitching]=useState(false);
 useEffect(()=>{setText(sessionStorage.getItem(`research-draft:${kind}:${topicId}`)||'');},[kind,topicId]);
 const configSeen=useRef(''),requestKey=useRef({payload:'',key:''});
 const fetcher=useCallback(async()=>{const [status,state,messages]=await Promise.allSettled([expanded?getCodexStatus():Promise.resolve(null),getChatState(topicId,kind),expanded?getChatMessages(topicId,offset,kind):Promise.resolve(null)]);if(state.status==='rejected')throw state.reason;return {status:status.status==='fulfilled'?status.value:null,state:state.value,messages:messages.status==='fulfilled'?messages.value:null,errors:[status,messages].flatMap(result=>result.status==='rejected'?[String(result.reason)]:[])};},[topicId,offset,kind,expanded]);
 const query=useResearchQuery(fetcher,()=>false,Boolean(topicId));
 const refresh=query.refresh;const liveRefresh=useRef(refresh);liveRefresh.current=refresh;
 const [toolProgress,setToolProgress]=useState('');
 const workerAvailable=!query.error&&Boolean(query.data?.status?.available);
 const data=query.data,models=data?.status?.models||[],state=data?.state;
 const stateCallback=useRef(onState);stateCallback.current=onState;const researchCallback=useRef(onResearchChange);researchCallback.current=onResearchChange;
 useEffect(()=>{if(query.error){stateCallback.current(null);return;}if(!data)return;if(data.messages)setTurns(data.messages.items);stateCallback.current(data.state);const config=data.state.config;if(config&&configSeen.current!==config.id){configSeen.current=config.id;setModel(config.model);setEffort(config.effort);setMaxTurns(config.max_auto_turns);setTimeoutSeconds(config.timeout_seconds);}else if(!config&&!model){const initial=data.status?.models?.find(item=>item.isDefault);if(initial){setModel(initial.model);setEffort(initial.defaultReasoningEffort);setMaxTurns(data.state.default_max_auto_turns);}}},[data,model,query.error]);
 useEffect(()=>{if(!commandId)return;let disposed=false;const timer=window.setInterval(()=>{void getCodexCommand(commandId).then(command=>{if(disposed||command.status==='queued'||command.status==='running')return;setCommandId('');if(command.result?.authUrl)setLoginUrl(command.result.authUrl);if(command.status==='failed')setError(command.result?.error_code||'codex_command_failed');void refresh();}).catch(err=>{if(!disposed){setError(String(err));setCommandId('');}});},1000);return()=>{disposed=true;clearInterval(timer);};},[commandId,refresh]);
 useEffect(()=>{if(data?.status?.authenticated)setLoginUrl('');},[data?.status?.authenticated]);
 useEffect(()=>{
  let source:EventSource|undefined,disposed=false,timer:number|undefined;
  void browserSession().then(()=>{if(disposed)return;source=new EventSource(`${API_BASE}/api/research/${kind}/${encodeURIComponent(topicId)}/chat/events`,{withCredentials:true});source.onmessage=e=>{const value=JSON.parse(e.data) as {kind:string;payload:{tool?:string;status?:string}};if(value.kind==='tool')setToolProgress(`${value.payload.tool||''} · ${value.payload.status||''}`);if(timer===undefined)timer=window.setTimeout(()=>{timer=undefined;void liveRefresh.current();researchCallback.current();},300);};}).catch(err=>{if(!disposed)setError(String(err));});
  return()=>{disposed=true;source?.close();if(timer!==undefined)clearTimeout(timer);};
 },[topicId,kind]);
 async function act(operation:()=>Promise<unknown>){setBusy(true);setError('');try{await operation();await refresh();researchCallback.current();}catch(err){setError(err instanceof Error?err.message:String(err));}finally{setBusy(false);}}
 async function send(){if(!state?.config){setError(m.modelRequired);return;}const payload=JSON.stringify([topicId,text,state.config.id]);if(requestKey.current.payload!==payload)requestKey.current={payload,key:crypto.randomUUID()};await sendCodexMessage(topicId,text,state.config.id,requestKey.current.key,kind);setText('');sessionStorage.removeItem(`research-draft:${kind}:${topicId}`);setOffset(0);}
 const selected=models.find(item=>item.model===model),configDirty=state?.config?.model!==model||state?.config?.effort!==effort||state?.config?.max_auto_turns!==maxTurns||state?.config?.timeout_seconds!==timeout;
 const currentTurn=state?.current_turn;
 const conversationStatus=query.error?'unavailable':!state?'loading':currentTurn?.status||'ready';
 const conversationLabel=conversationStatus in m?m[conversationStatus as keyof typeof m]:m.unknown;
 const limits=data?.status?.rate_limits;const buckets=limits?.rateLimitsByLimitId?Object.values(limits.rateLimitsByLimitId):limits?.rateLimits?[limits.rateLimits]:[];
 const content = <section id='research-chat' className={styles.panel} aria-label={m.title}>
  <div className={styles.toolbar}><h2>{m.title}</h2>{!dock&&<button type="button" className={styles.button} aria-expanded={expanded} aria-controls="research-discussion-body" onClick={()=>onExpandedChange(!expanded)}>{expanded?(locale==='zh-CN'?'收起讨论':'Collapse discussion'):(locale==='zh-CN'?'展开讨论':'Open discussion')}</button>}<span role='status' aria-live='polite' aria-atomic='true' aria-label={m.replyStatus} className={chatStyles.replyStatus} data-state={conversationStatus}>{conversationLabel}</span></div><p className={styles.muted}>{m.local}</p>
  {currentTurn?.error_code&&!query.error&&<p className={styles.error}>{currentTurn.error_code}</p>}
  {(error||query.error)&&<p role='alert' className={styles.error}>{error||query.error}</p>}{notice&&<p role='status'>{m[notice]}</p>}{data?.errors.map((message,index)=><p role='alert' key={index} className={styles.error}>{message}</p>)}
  {!state?.config&&<p role='status'>{m.configMissing}</p>}{workerAvailable&&!data?.status?.authenticated&&<p role='status'>{locale==='zh-CN'?'请登录后继续研究':'Sign in to continue research'}</p>}{state?.block_reason&&<p role='alert' className={styles.error}>{m.block}: {state.block_reason}</p>}{kind==='topics'&&state?.paused&&<p role='status'>{m.paused}</p>}
  <div id='research-discussion-body' className={styles.discussionBody} hidden={!expanded}>
  <details><summary>{locale==='zh-CN'?'研究设置与账号':'Research settings & account'}</summary>
  <div className={styles.toolbar}><span>{data?.status?.account?.email} {data?.status?.account?.planType}</span><button className={styles.button} disabled={busy||!!commandId||!workerAvailable} onClick={()=>void act(async()=>{const cmd=await commandCodex(data?.status?.authenticated?'logout':'login');setCommandId(cmd.id);})}>{data?.status?.authenticated?m.logout:m.login}</button><button className={styles.button} disabled={busy||!!commandId||!workerAvailable} onClick={()=>void act(async()=>{const cmd=await commandCodex('refresh');setCommandId(cmd.id);})}>{m.refreshAccount}</button></div>
  {loginUrl&&<p><a href={loginUrl} target='_blank' rel='noopener noreferrer'>{m.loginLink}</a> · {m.loginWaiting}</p>}
  <details><summary>{m.quota}</summary>{!buckets.length?<p>{m.unknown}</p>:buckets.map((bucket,i)=><div key={i}>{bucket.limitName}{[bucket.primary,bucket.secondary].filter(x=>x!=null).map((window,j)=><p key={j}>{Math.max(0,100-window.usedPercent).toFixed(0)}% · {m.reset}: {new Date(window.resetsAt*1000).toLocaleString(locale)}</p>)}</div>)}</details>
  <div className={chatStyles.settings}><label>{m.model}<SelectControl layer={dock?1352:undefined} aria-label={m.model} value={model} placeholder={m.unknown} invalid={Boolean(model)&&!selected} options={[...(!selected&&model?[{value:model,label:model,disabled:true}]:[]),...models.map(item=>({value:item.model,label:item.displayName}))]} onValueChange={value=>{const next=models.find(item=>item.model===value);if(!next)return;const nextEffort=selectEffort(next,effort);setNotice(nextEffort!==effort?'changed':'');setModel(next.model);setEffort(nextEffort);}}/></label><label>{m.effort}<SelectControl layer={dock?1352:undefined} aria-label={m.effort} value={effort} placeholder={m.unknown} options={(selected?.supportedReasoningEfforts||[]).map(item=>({value:item.reasoningEffort,label:item.reasoningEffort}))} onValueChange={setEffort}/></label>{kind==='topics'&&<label>{m.autoBudget}<input type='number' min={1} max={100} value={maxTurns} onChange={e=>setMaxTurns(Number(e.target.value))}/></label>}<label>{m.timeout}<input type='number' min={60} max={3600} value={timeout} onChange={e=>setTimeoutSeconds(Number(e.target.value))}/></label></div>
  <p><button className={styles.button} disabled={disabled||busy||!workerAvailable||!selected||!configDirty||state?.driver==='external_codex'} onClick={()=>void act(async()=>{await configureCodex(topicId,{model,effort,max_auto_turns:maxTurns,timeout_seconds:timeout},undefined,kind);setNotice('saved');})}>{m.save}</button>{state?.config&&<span> · {m.configuration} {state.config.revision}</span>}</p>
  </details>
  {state?.connected&&<><p>{kind==='topics'&&<>{m.autoUsed}: {state.auto_turns_used} / {state.approved_config?.max_auto_turns??m.unknown} · </>}{m.manualUsed}: {state.manual_turns_used}</p>{kind==='topics'&&state.paused&&<p role='status'>{m.paused}</p>}{state.block_reason&&<p className={styles.error}>{m.block}: {state.block_reason}</p>}<div className={styles.toolbar}>{kind==='topics'&&<button className={styles.button} disabled={busy||configDirty||state.driver!=='platform_codex'} onClick={()=>void act(()=>controlCodex(topicId,state.paused?'resume':'pause',state.config?.id,kind))}>{state.paused?m.resume:m.pause}</button>}<button className={styles.button} disabled={busy||!currentTurn||!['queued','running','dispatching','uncertain'].includes(currentTurn.status)} onClick={()=>void act(()=>controlCodex(topicId,'stop',undefined,kind))}>{locale==='zh-CN'?'停止 AI 回复':'Stop AI reply'}</button>{kind==='topics'&&<button className={styles.button} onClick={()=>setSwitching(!switching)}>{state.driver==='platform_codex'?m.external:m.platform}</button>}</div>{switching&&<div><p>{m.switchNote}</p><button className={styles.button} disabled={busy} onClick={()=>void act(async()=>{await controlCodex(topicId,state.driver==='platform_codex'?'external':'platform');setSwitching(false);})}>{m.switchConfirm}</button></div>}</>}
  {toolProgress&&<p role='status' className={styles.small}>{toolProgress}</p>}
  <div className={chatStyles.messages} aria-label={m.title}>{!turns.length&&<p className={styles.muted}>{m.empty}</p>}{turns.map(turn=><article key={turn.id} className={chatStyles.message}><strong>{turn.kind==='analysis'?m.analysis:m.you}</strong><p className={styles.prose}>{turn.user_text}</p><div className={chatStyles.answer}><strong>Codex · {turn.status in m?m[turn.status as keyof typeof m]:turn.status}</strong><ResearchText text={turn.assistant_text||'…'}/>{turn.error_code&&<p className={styles.error}>{turn.error_code}</p>}<span className={styles.small}>{turn.effective_model} {turn.effective_effort}</span>{turn.usage&&<CodexUsage usage={turn.usage}/>}</div></article>)}</div>
  <div className={styles.footer}><button className={styles.button} disabled={!data?.messages||offset+10>=data.messages.total} onClick={()=>setOffset(offset+10)}>{m.earlier}</button><button className={styles.button} disabled={offset===0} onClick={()=>setOffset(Math.max(0,offset-10))}>{m.latest}</button></div>
  <form onSubmit={e=>{e.preventDefault();if(!busy)void act(send);}} className={chatStyles.composer}><label className={styles.label}>{m.title}<textarea className={styles.input} value={text} maxLength={12000} onChange={e=>{setText(e.target.value);sessionStorage.setItem(`research-draft:${kind}:${topicId}`,e.target.value);}} placeholder={m.placeholder}/></label><button className={styles.button} type='submit' disabled={disabled||busy||!workerAvailable||!text.trim()||!state?.config||configDirty||state.driver!=='platform_codex'||!data?.status?.authenticated}>{busy?m.working:m.send}</button></form>
  </div>
 </section>;
 return dock?<DiscussionDock expanded={expanded} onExpandedChange={onExpandedChange}>{content}</DiscussionDock>:content;
}
