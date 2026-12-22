import {draftNavigationNotice,type ResearchNotice} from '@/utils/researchNavigationStatus';
import { useWorkspaceDomId } from "@/components/workspace/WorkspaceTabContext";
import { useWorkspaceActive, useWorkspaceDirty } from "@/components/workspace/WorkspaceTabContext";
import {conversationStatus as resolveConversationStatus,queueWaitSeconds} from '@/utils/codex';
import {researchContextMessages} from '@/i18n/messages/research-context';
import ResearchMaterials,{pasteMaterialFiles,dropMaterialFiles,TurnArtifactCards,referenceKey,type MaterialsHandle,type MaterialsState} from './ResearchMaterials';
import materialStyles from './ResearchMaterials.module.css';
import ResearchMarkdown from './ResearchMarkdown';
import ResearchTextarea from './ResearchTextarea';
import { Button } from "@/components/workspace/Button";
import type {ResearchDraftScope,ResearchDraftWorkspace} from '@/types/research-task-drafts';
import {getResearchDraftWorkspace,getResearchDraftMessages,sendResearchDraftMessage,configureResearchDraft,controlResearchDraft,researchDraftPath} from '@/api/research-task-drafts';
import {researchWorkspaceMessages} from '@/i18n/messages/research-workspace';
import DiscussionDock from './DiscussionDock';
import CodexUsage from './CodexUsage';
import ResearchTokenUsage from './ResearchTokenUsage';
import {SelectControl} from '@/components/workspace/SelectControl';
import {useCallback,useEffect,useRef,useState} from 'react';
import {useI18n} from '@/i18n/provider';
import {codexMessages} from '@/i18n/messages/codex';
import {getCodexStatus,getChatState,getChatMessages,configureCodex,sendCodexMessage,controlCodex,commandCodex,getCodexCommand,type ChatKind} from '@/api/codex';
import {API_BASE} from '@/api/client';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {selectEffort} from '@/utils/codex';
import type {ChatState,CodexTurn} from '@/types/codex';
import styles from '@/styles/Research.module.css';
import chatStyles from '@/styles/CodexChat.module.css';

export function CodexApprovalSummary({state}:{state:ChatState|null}) {
 const {locale}=useI18n();const m=codexMessages[locale],config=state?.config;
 if(!config)return <p>{m.configMissing}</p>;
 return <div><p>{m.approveNote}</p><p>{config.model} · {config.effort} · v{config.revision}</p><p>{m.autoBudget}: {config.max_auto_turns} · {m.autoTokenLimit}: {config.max_auto_tokens??m.noTokenLimit} · {m.timeout}: {config.timeout_seconds ?? m.noTimeout}</p></div>;
}

export default function CodexChat({topicId,kind='topics',taskDraftId,draftScope,onWorkspace,membershipRevision,visible=true,continuous=false,disabled=false,dock=false,expanded,onExpandedChange,onState,onResearchStatus,onResearchChange,inlineMaterials=false,onMaterialsPanel}:{inlineMaterials?:boolean;onMaterialsPanel?:(inline:boolean)=>void;topicId:string;kind?:ChatKind;taskDraftId?:string;draftScope?:ResearchDraftScope;membershipRevision?:number;visible?:boolean;onWorkspace?:(workspace:ResearchDraftWorkspace)=>void;continuous?:boolean;disabled?:boolean;dock?:boolean;expanded:boolean;onExpandedChange:(open:boolean)=>void;onState:(state:ChatState|null)=>void;onResearchStatus?:(notice:ResearchNotice|undefined)=>void;onResearchChange:()=>void}) {
 const {locale}=useI18n();const m=codexMessages[locale];
 const [offset,setOffset]=useState(0),[model,setModel]=useState(''),[effort,setEffort]=useState(''),[maxTurns,setMaxTurns]=useState(5),[maxTokens,setMaxTokens]=useState<number|null>(null),[timeout,setTimeoutSeconds]=useState<number|null>(null),[text,setText]=useState(''),[error,setError]=useState(''),[notice,setNotice]=useState<''|'saved'|'changed'>(''),[busy,setBusy]=useState(false),[loginUrl,setLoginUrl]=useState(''),[commandId,setCommandId]=useState(''),[turns,setTurns]=useState<CodexTurn[]>([]),[switching,setSwitching]=useState(false);
 useEffect(()=>{setText(sessionStorage.getItem(`research-draft:${kind}:${topicId}${taskDraftId?`:${taskDraftId}`:''}`)||'');},[kind,topicId,taskDraftId]);
 const materialsRef=useRef<MaterialsHandle>(null),[materials,setMaterials]=useState<MaterialsState>({references:[],ready:false});
 const materialsEnabled=!!draftScope||kind==='topics'||!!taskDraftId;
 const messageRevision=turns.map(turn=>`${turn.id}:${turn.status}:${turn.assistant_text}`).join('\n');
 const messageList=useRef<HTMLDivElement>(null),followBottom=useRef(true),[newMessages,setNewMessages]=useState(false);
 const lastReadRevision=useRef(messageRevision);
 useEffect(()=>{
  if(!continuous||!visible||!messageList.current)return;
  if(followBottom.current&&offset===0){
   messageList.current.scrollTop=messageList.current.scrollHeight;
   setNewMessages(false);
  }else if(lastReadRevision.current!==messageRevision)setNewMessages(true);
  lastReadRevision.current=messageRevision;
 },[messageRevision,continuous,offset,visible]);
 const configSeen=useRef(''),requestKey=useRef({payload:'',key:''});
 const scopeProject=draftScope?.projectId,scopeDraft=draftScope?.draftId;
 const workspaceActive=useWorkspaceActive();
 const domId=useWorkspaceDomId();
 useWorkspaceDirty(`chat:${topicId}`,!!text.trim());
 const fetcher=useCallback(async()=>{let workspace:ResearchDraftWorkspace|null=null;if(scopeProject&&scopeDraft)workspace=await getResearchDraftWorkspace({projectId:scopeProject,draftId:scopeDraft});const [status,state,messages]=await Promise.allSettled([expanded?getCodexStatus():Promise.resolve(null),workspace?Promise.resolve(workspace.chat):getChatState(topicId,kind),expanded?(scopeProject&&scopeDraft?getResearchDraftMessages({projectId:scopeProject,draftId:scopeDraft},offset):getChatMessages(topicId,offset,kind,taskDraftId)):Promise.resolve(null)]);if(state.status==='rejected')throw state.reason;return {workspace,status:status.status==='fulfilled'?status.value:null,state:state.value,messages:messages.status==='fulfilled'?messages.value:null,runtimeError:status.status==='rejected',errors:[status,messages].flatMap(result=>result.status==='rejected'?[String(result.reason)]:[])};},[topicId,offset,kind,expanded,taskDraftId,scopeProject,scopeDraft]);
 const query=useResearchQuery(fetcher,()=>false,Boolean(topicId));
 const refresh=query.refresh;const liveRefresh=useRef(refresh);liveRefresh.current=refresh;
 useEffect(()=>{if(membershipRevision&&scopeDraft)void liveRefresh.current();},[membershipRevision,scopeDraft]);
 const [toolProgress,setToolProgress]=useState('');
 const workerAvailable=!query.error&&Boolean(query.data?.status?.available);
 const data=query.data,models=data?.status?.models||[],state=data?.state;
 const chatReady=Boolean(data);
 const effectiveKind=data?.workspace?.conversation_kind==='topic'?'topics':kind;
 const workspaceCallback=useRef(onWorkspace);workspaceCallback.current=onWorkspace;
 useEffect(()=>{if(data?.workspace)workspaceCallback.current?.(data.workspace);},[data?.workspace]);
 const stateCallback=useRef(onState);stateCallback.current=onState;const researchCallback=useRef(onResearchChange);researchCallback.current=onResearchChange;
 useEffect(()=>{if(query.error){stateCallback.current(null);return;}if(!data)return;if(data.messages)setTurns(data.messages.items);stateCallback.current(data.state);const config=data.state.config;if(config&&configSeen.current!==config.id){configSeen.current=config.id;setModel(config.model);setEffort(config.effort);setMaxTurns(config.max_auto_turns);setMaxTokens(config.max_auto_tokens);setTimeoutSeconds(config.timeout_seconds);}else if(!config&&!model){const initial=data.status?.models?.find(item=>item.isDefault);if(initial){setModel(initial.model);setEffort(initial.defaultReasoningEffort);setMaxTurns(data.state.default_max_auto_turns);}}},[data,model,query.error]);
 useEffect(()=>{if(!workspaceActive||!commandId)return;let disposed=false;const timer=window.setInterval(()=>{void getCodexCommand(commandId).then(command=>{if(disposed||command.status==='queued'||command.status==='running')return;setCommandId('');if(command.result?.authUrl)setLoginUrl(command.result.authUrl);if(command.status==='failed')setError(command.result?.error_code||'codex_command_failed');void refresh();}).catch(err=>{if(!disposed){setError(String(err));setCommandId('');}});},1000);return()=>{disposed=true;clearInterval(timer);};},[commandId,refresh,workspaceActive]);
 useEffect(()=>{if(data?.status?.authenticated)setLoginUrl('');},[data?.status?.authenticated]);
 useEffect(()=>{
  // The successful state read already established the browser session. Failed
  // setup belongs to the retrying query, not a persistent user-action error.
  if(!workspaceActive||!chatReady)return;
  let timer:number|undefined;
  const source=new EventSource(`${API_BASE}${scopeProject&&scopeDraft?`${researchDraftPath({projectId:scopeProject,draftId:scopeDraft})}/events`:`/api/research/${kind}/${encodeURIComponent(topicId)}/chat/events${taskDraftId?`?task_draft_id=${encodeURIComponent(taskDraftId)}`:''}`}`,{withCredentials:true});source.onmessage=e=>{const value=JSON.parse(e.data) as {kind:string;payload:{tool?:string;status?:string}};if(value.kind==='tool')setToolProgress(`${value.payload.tool||''} · ${value.payload.status||''}`);if(timer===undefined)timer=window.setTimeout(()=>{timer=undefined;void liveRefresh.current();researchCallback.current();},300);};
  return()=>{source.close();if(timer!==undefined)clearTimeout(timer);};
 },[chatReady,topicId,kind,taskDraftId,scopeProject,scopeDraft,workspaceActive]);
 async function act(operation:()=>Promise<unknown>){setBusy(true);setError('');try{await operation();await refresh();researchCallback.current();}catch(err){setError(err instanceof Error?err.message:String(err));}finally{setBusy(false);}}
 async function send(){if(!state?.config){setError(m.modelRequired);return;}const payload=JSON.stringify([topicId,taskDraftId,text,state.config.id,materials.references,materials.revision]),storageKey=`research-message:${kind}:${topicId}:${taskDraftId||'general'}`,saved=sessionStorage.getItem(storageKey);if(requestKey.current.payload!==payload)requestKey.current={payload,key:saved&&saved.slice(37)===payload?saved.slice(0,36):crypto.randomUUID()};sessionStorage.setItem(storageKey,`${requestKey.current.key}\n${payload}`);await (draftScope?sendResearchDraftMessage(draftScope,text,state.config.id,requestKey.current.key,materialsEnabled?materials.references:undefined,materials.revision):sendCodexMessage(topicId,text,state.config.id,requestKey.current.key,kind,taskDraftId,materialsEnabled?materials.references:undefined,materials.revision));requestKey.current={payload:'',key:''};sessionStorage.removeItem(storageKey);setText('');sessionStorage.removeItem(`research-draft:${kind}:${topicId}${taskDraftId?`:${taskDraftId}`:''}`);setOffset(0);}
 const selected=models.find(item=>item.model===model),configDirty=state?.config?.model!==model||state?.config?.effort!==effort||state?.config?.max_auto_turns!==maxTurns||state?.config?.max_auto_tokens!==maxTokens||state?.config?.timeout_seconds!==timeout;
 const currentTurn=state?.current_turn;
 const failedTurn=['failed','interrupted'].includes(currentTurn?.status||'')?turns.find(turn=>turn.id===currentTurn?.id):undefined;
 async function retryFailed(){if(!failedTurn||!state?.config)return;const storageKey=`research-retry:${failedTurn.id}:${state.config.id}`,key=sessionStorage.getItem(storageKey)||crypto.randomUUID();sessionStorage.setItem(storageKey,key);await (draftScope?controlResearchDraft(draftScope,'retry',state.config.id,failedTurn.id,key):sendCodexMessage(topicId,failedTurn.user_text,state.config.id,key,kind,taskDraftId,failedTurn.context_references));sessionStorage.removeItem(storageKey);setOffset(0);}
 const conversationStatus=resolveConversationStatus(state,data?.status,!!query.error||!!data?.runtimeError);
 const noticeCallback=useRef(onResearchStatus);noticeCallback.current=onResearchStatus;
 useEffect(()=>{if(data&&!query.error&&!data.runtimeError)noticeCallback.current?.(draftNavigationNotice(conversationStatus));},[data,query.error,conversationStatus]);
 const conversationLabel=conversationStatus in m?m[conversationStatus as keyof typeof m]:m.unknown;
 const limits=data?.status?.rate_limits;const buckets=limits?.rateLimitsByLimitId?Object.values(limits.rateLimitsByLimitId):limits?.rateLimits?[limits.rateLimits]:[];

 const replying=['queued','running','dispatching','uncertain'].includes(currentTurn?.status||'');
 const readOnly=disabled&&!replying;
 const modelReady=!!selected?.supportedReasoningEfforts.some(item=>item.reasoningEffort===effort);
 const tokenLimitValid=maxTokens===null||Number.isSafeInteger(maxTokens)&&maxTokens>0;
 const canSend=tokenLimitValid&&(!materialsEnabled||materials.ready)&&modelReady&&!disabled&&!busy&&workerAvailable&&!!text.trim()&&!!state?.config&&!configDirty&&state.driver==='platform_codex'&&!!data?.status?.authenticated&&!replying;
 const stopReply=()=>act(()=>draftScope?controlResearchDraft(draftScope,'stop'):controlCodex(topicId,'stop',undefined,kind));
 const togglePause=()=>act(()=>draftScope?controlResearchDraft(draftScope,state?.paused?'resume':'pause',state?.config?.id):controlCodex(topicId,state?.paused?'resume':'pause',state?.config?.id,kind));
 const content = <section id={domId("research-chat")} className={`${styles.panel} ${continuous?chatStyles.continuous:''}`} aria-label={m.title}>
  <div className={chatStyles.chatHeader}>
   {!continuous&&<h2>{m.title}</h2>}
   {!dock&&!continuous&&<Button variant='ghost' aria-expanded={expanded} aria-controls={domId("research-discussion-body")} onClick={()=>onExpandedChange(!expanded)}>{expanded?(locale==='zh-CN'?'收起讨论':'Collapse discussion'):(locale==='zh-CN'?'展开讨论':'Open discussion')}</Button>}
   <span role='status' aria-live='polite' aria-atomic='true' aria-label={m.replyStatus} className={chatStyles.replyStatus} data-state={conversationStatus}>{readOnly&&conversationStatus==='ready'?m.historyTitle:conversationLabel}</span>
   {state?.connected&&<details className={chatStyles.operationMenu}><summary>{locale==='zh-CN'?'研究操作':'Research actions'}</summary><div>
    <p className={styles.small}>{effectiveKind==='topics'&&<>{m.autoUsed}: {state.auto_turns_used} / {state.approved_config?.max_auto_turns??m.unknown} · </>}{m.manualUsed}: {state.manual_turns_used}</p>
    {effectiveKind==='topics'&&<><Button variant='ghost' disabled={busy||configDirty||state.driver!=='platform_codex'} onClick={()=>void togglePause()}>{state.paused?m.resume:m.pause}</Button><Button variant='ghost' onClick={()=>setSwitching(!switching)}>{state.driver==='platform_codex'?m.external:m.platform}</Button></>}
    {switching&&<div><p>{m.switchNote}</p><Button disabled={busy} onClick={()=>void act(async()=>{await (draftScope?controlResearchDraft(draftScope,state.driver==='platform_codex'?'external':'platform'):controlCodex(topicId,state.driver==='platform_codex'?'external':'platform'));setSwitching(false);})}>{m.switchConfirm}</Button></div>}
   </div></details>}
  </div>
  <div id={domId("research-discussion-body")} className={`${styles.discussionBody} ${chatStyles.content}`} hidden={!expanded}>
   {(error||query.error)&&<p role='alert' className={styles.error}>{error||query.error}</p>}{notice&&<p role='status'>{m[notice]}</p>}{data?.errors.map((message,index)=><p role='alert' key={index} className={styles.error}>{message}</p>)}
   {conversationStatus==='offline'&&<p role='alert' className={styles.error}>{m.offline}. {m.recoverService}</p>}
   {currentTurn?.status==='queued'&&currentTurn.created_at&&data?.status?.checked_at&&<p role='status'>{m.queueSince}: {queueWaitSeconds(currentTurn.created_at,data.status.checked_at)} {m.seconds}</p>}
   {data?.status&&<details><summary>{m.serviceDetails}</summary><p>{m.heartbeat}: {data.status.heartbeat_at?new Date(data.status.heartbeat_at).toLocaleString(locale):'—'} · {m.checked}: {new Date(data.status.checked_at).toLocaleString(locale)}</p>{data.status.last_error&&<p>{data.status.last_error}</p>}<Button variant='ghost' onClick={()=>void refresh()}>{m.retryStatus}</Button></details>}
   {currentTurn?.error_code&&!query.error&&<p role='alert' className={styles.error}>{currentTurn.error_code}</p>}
   {state?.block_reason&&<p role='alert' className={styles.error}>{m.block}: {state.block_reason==='ai_token_usage_unknown'?m.usageUnknownBlock:state.block_reason==='ai_token_budget_exhausted'?m.tokenExhaustedBlock:state.block_reason}</p>}
   {state?.token_usage&&<ResearchTokenUsage usage={state.token_usage}/>}
   {state?.paused&&effectiveKind==='topics'&&state.approved_plan_id&&!replying&&<div className={chatStyles.processCard}><span>{m.paused}</span><Button disabled={busy||configDirty||state.driver!=='platform_codex'} onClick={()=>void togglePause()}>{m.resume}</Button></div>}
   {failedTurn&&<Button disabled={disabled||busy||!workerAvailable||!state?.config||configDirty||state.driver!=='platform_codex'||!data?.status?.authenticated} onClick={()=>void act(retryFailed)}>{m.retryFailed}</Button>}
   {toolProgress&&replying&&<p role='status' className={styles.small}>{toolProgress}</p>}
   <div ref={messageList} onScroll={e=>{const node=e.currentTarget;followBottom.current=node.scrollHeight-node.scrollTop-node.clientHeight<64;if(followBottom.current)setNewMessages(false);}} className={chatStyles.messages} aria-label={m.title}>
    {!turns.length&&data?.messages&&<p className={styles.muted}>{readOnly||state?.config?m.noMessages:m.empty}</p>}
    {turns.map(turn=><article key={turn.id} className={chatStyles.message}>
     {turn.id===data?.workspace?.draft.initial_turn_id||turn.kind!=='chat'?<div className={chatStyles.processCard}>{turn.kind==='analysis'?m.analysis:researchWorkspaceMessages[locale].handoff}</div>:<div className={chatStyles.userMessage}><span>{m.you}</span><p className={styles.prose}>{turn.user_text}</p>{!!turn.context_references?.length&&<div className={materialStyles.historyTags}>{turn.context_references.map((reference,index)=><button type='button' key={index} onClick={()=>materialsRef.current?.openReference(reference,true)}>{materials.items?.find(item=>referenceKey(item.reference)===referenceKey(reference))?.title||`${researchContextMessages[locale][reference.kind]} · ${reference.id?.slice(0,8)||reference.strategy_type}`}{reference.revision?` · v${reference.revision}`:''}{reference.pages?.length?` · ${researchContextMessages[locale].page} ${reference.pages.join(', ')}`:''}</button>)}</div>}</div>}
     <div className={chatStyles.answer}><div className={chatStyles.author}>Codex <span>{turn.status in m?m[turn.status as keyof typeof m]:turn.status}</span></div><ResearchMarkdown text={turn.assistant_text||'…'} topicId={data?.workspace?.draft.topic_id||(!draftScope&&kind==='topics'?topicId:undefined)}/><TurnArtifactCards artifacts={turn.artifacts} onOpen={reference=>materialsRef.current?.openReference(reference,true)}/>{turn.error_code&&<p className={styles.error}>{turn.error_code}</p>}<span className={chatStyles.messageMeta}>{turn.effective_model} {turn.effective_effort}</span>{turn.usage&&<CodexUsage usage={turn.usage}/>}</div>
    </article>)}
   </div>
   {continuous&&newMessages&&offset===0&&<Button variant='ghost' onClick={()=>{followBottom.current=true;setNewMessages(false);if(messageList.current)messageList.current.scrollTop=messageList.current.scrollHeight;}}>{locale==='zh-CN'?'查看最新消息':'View latest messages'}</Button>}
   {(offset>0||!!data?.messages&&offset+10<data.messages.total)&&<div className={styles.footer}><Button variant='ghost' disabled={!data?.messages||offset+10>=data.messages.total} onClick={()=>setOffset(offset+10)}>{m.earlier}</Button><Button variant='ghost' disabled={offset===0} onClick={()=>{followBottom.current=true;setOffset(Math.max(0,offset-10));}}>{m.latest}</Button></div>}
   <div className={readOnly ? chatStyles.readOnlySurface : chatStyles.composerSurface} onDragOver={e=>{if(materialsEnabled&&e.dataTransfer.types.includes('Files'))e.preventDefault();}} onDrop={e=>{if(materialsEnabled)dropMaterialFiles(e,materialsRef.current);}} onPaste={e=>{if(materialsEnabled)pasteMaterialFiles(e,materialsRef.current);}}>
    {materialsEnabled&&<ResearchMaterials ref={materialsRef} showAddControls={!readOnly} inlineAllowed={inlineMaterials} onPanelDisplay={onMaterialsPanel} scope={draftScope?{kind:'draft',id:draftScope.draftId}:taskDraftId?{kind:'draft',id:taskDraftId}:{kind:'topic',id:topicId}} storageKey={`research-context:${draftScope?.draftId||taskDraftId||topicId}`} onChange={setMaterials} disabled={disabled||busy} inputModalities={selected?.inputModalities} refreshToken={messageRevision}/>}
    {!readOnly&&<>
    <form data-workspace-dirty-managed onSubmit={e=>{e.preventDefault();if(canSend)void act(send);}} className={chatStyles.composer}>
     <label className={styles.label}><span className={chatStyles.srOnly}>{m.title}</span><ResearchTextarea className={styles.input} value={text} maxLength={12000} onChange={e=>{let value=e.target.value;if(materialsEnabled&&/(^|\s)@$/.test(value)&&!('isComposing' in e.nativeEvent&&e.nativeEvent.isComposing)){value=value.slice(0,-1);materialsRef.current?.openSearch();}setText(value);sessionStorage.setItem(`research-draft:${kind}:${topicId}${taskDraftId?`:${taskDraftId}`:''}`,value);}} placeholder={m.placeholder}/></label>
     <div className={chatStyles.sendRow}><small>{locale==='zh-CN'?'Enter 换行 · Ctrl / ⌘ + Enter 发送':'Enter for a new line · Ctrl / ⌘ + Enter to send'}</small>{replying?<Button disabled={busy} onClick={()=>void stopReply()}>{locale==='zh-CN'?'停止 AI 回复':'Stop AI reply'}</Button>:<Button variant='primary' type='submit' disabled={!canSend}>{busy?m.working:m.send}</Button>}</div>
    </form>
    <div className={chatStyles.modelBar}><label>{m.model}<SelectControl layer={dock?"calc(var(--layer-drawer) + 2)":undefined} aria-label={m.model} value={model} placeholder={m.unknown} invalid={Boolean(model)&&!selected} options={[...(!selected&&model?[{value:model,label:model,disabled:true}]:[]),...models.map(item=>({value:item.model,label:item.displayName}))]} onValueChange={value=>{const next=models.find(item=>item.model===value);if(!next)return;const nextEffort=selectEffort(next,effort);setNotice(nextEffort!==effort?'changed':'');setModel(next.model);setEffort(nextEffort);}}/></label><label>{m.effort}<SelectControl layer={dock?"calc(var(--layer-drawer) + 2)":undefined} aria-label={m.effort} value={effort} placeholder={m.unknown} options={(selected?.supportedReasoningEfforts||[]).map(item=>({value:item.reasoningEffort,label:item.reasoningEffort}))} onValueChange={setEffort}/></label>  <details className={chatStyles.settingsMenu}><summary>{locale==='zh-CN'?'设置':'Settings'} · {timeout===null?m.noTimeout:`${timeout}s`}</summary><div className={chatStyles.settingsBody}>
  <div className={styles.toolbar}><span>{data?.status?.account?.email} {data?.status?.account?.planType}</span><Button type="submit" variant="secondary" className={styles.button} disabled={busy||!!commandId||!workerAvailable} onClick={()=>void act(async()=>{const cmd=await commandCodex(data?.status?.authenticated?'logout':'login');setCommandId(cmd.id);})}>{data?.status?.authenticated?m.logout:m.login}</Button><Button type="submit" variant="secondary" className={styles.button} disabled={busy||!!commandId||!workerAvailable} onClick={()=>void act(async()=>{const cmd=await commandCodex('refresh');setCommandId(cmd.id);})}>{m.refreshAccount}</Button></div>
  {loginUrl&&<p><a href={loginUrl} target='_blank' rel='noopener noreferrer'>{m.loginLink}</a> · {m.loginWaiting}</p>}
  <details><summary>{m.quota}</summary>{!buckets.length?<p>{m.unknown}</p>:buckets.map((bucket,i)=><div key={i}>{bucket.limitName}{[bucket.primary,bucket.secondary].filter(x=>x!=null).map((window,j)=><p key={j}>{Math.max(0,100-window.usedPercent).toFixed(0)}% · {m.reset}: {new Date(window.resetsAt*1000).toLocaleString(locale)}</p>)}</div>)}</details>
  <div className={chatStyles.settings}>{effectiveKind==='topics'&&<label>{m.autoBudget}<input type='number' min={1} max={100} value={maxTurns} onChange={e=>setMaxTurns(Number(e.target.value))}/></label>}<label>{m.autoTokenLimit}<input type='number' min={1} max={Number.MAX_SAFE_INTEGER} step={1} value={maxTokens??''} placeholder={m.noTokenLimit} onChange={e=>setMaxTokens(e.target.value===''?null:Number(e.target.value))}/></label><label>{m.timeout}<input type='number' min={60} max={3600} value={timeout ?? ''} placeholder={m.noTimeout} onChange={e=>setTimeoutSeconds(e.target.value === '' ? null : Number(e.target.value))}/></label></div>
  <p className={styles.small}>{m.timeoutHint}</p><p className={styles.small}>{m.tokenBudgetHint}</p>
  <p><Button type="submit" variant="secondary" className={styles.button} disabled={disabled||busy||!workerAvailable||!selected||!tokenLimitValid||!configDirty||state?.driver==='external_codex'} onClick={()=>void act(async()=>{await (draftScope?configureResearchDraft(draftScope,{model,effort,max_auto_turns:maxTurns,max_auto_tokens:maxTokens,timeout_seconds:timeout}):configureCodex(topicId,{model,effort,max_auto_turns:maxTurns,max_auto_tokens:maxTokens,timeout_seconds:timeout},undefined,kind));setNotice('saved');})}>{m.save}</Button>{state?.config&&<span> · {m.configuration} {state.config.revision}</span>}</p>
  </div></details></div>
    <span className={chatStyles.accountState} role='status'>{!data?.status?(data?.runtimeError?m.unavailable:m.connecting):!workerAvailable?m.offline:!data?.status?.authenticated?(locale==='zh-CN'?'未登录 · 请打开设置':'Signed out · Open Settings'):!modelReady?(locale==='zh-CN'?'所选模型或推理强度不可用，请重新选择':'Selected model or effort is unavailable. Choose an available option.'):(locale==='zh-CN'?'账号已就绪':'Account ready')}</span>
    {configDirty&&state?.config&&<p role='status' className={chatStyles.configNotice}>{locale==='zh-CN'?'配置有未保存的修改，请先在设置中保存。':'Configuration has unsaved changes. Save them in Settings before sending.'}</p>}
    {!state?.config&&<p role='status'>{m.configMissing}</p>}
    {workerAvailable&&!data?.status?.authenticated&&<p role='status'>{locale==='zh-CN'?'请在设置中登录后继续研究':'Sign in through Settings to continue research'}</p>}
    </>}
   </div>
  </div>
 </section>;
 return dock?<DiscussionDock expanded={expanded} onExpandedChange={onExpandedChange}>{content}</DiscussionDock>:content;
}
