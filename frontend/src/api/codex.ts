import type {ContextReference} from '@/types/research-context';
import { researchBrowser } from './research-browser';
import type {ChatState,ConfigurationInput,CodexConfiguration,CodexStatus,CommandResult,TurnPage} from '@/types/codex';
export type ChatKind='topics'|'projects';
const topic=(id:string,kind:ChatKind='topics')=>`/api/research/${kind}/${encodeURIComponent(id)}/chat`;
function post(body:unknown,key=crypto.randomUUID()):RequestInit{return {method:'POST',headers:{'Idempotency-Key':key},body:JSON.stringify(body)};}
export const getCodexStatus=()=>researchBrowser<CodexStatus>('/api/research/codex/status');
export const getChatState=(id:string,kind:ChatKind='topics')=>researchBrowser<ChatState>(topic(id,kind));
export const getChatMessages=(id:string,offset=0,kind:ChatKind='topics',taskDraftId?:string)=>researchBrowser<TurnPage>(`${topic(id,kind)}/messages?limit=10&offset=${offset}${taskDraftId?`&task_draft_id=${encodeURIComponent(taskDraftId)}`:''}`);
export const configureCodex=(id:string,config:ConfigurationInput,key?:string,kind:ChatKind='topics')=>researchBrowser<CodexConfiguration>(`${topic(id,kind)}/configuration`,post(config,key));
export const sendCodexMessage=(id:string,text:string,config_id:string,key:string,kind:ChatKind='topics',taskDraftId?:string,context_references?:ContextReference[],context_revision?:number)=>researchBrowser<{id:string;status:string}>(`${topic(id,kind)}/messages`,post({text,config_id,context_references,context_revision,...(taskDraftId?{task_draft_id:taskDraftId}:{})},key));
export const controlCodex=(id:string,action:'pause'|'resume'|'stop'|'external'|'platform',config_id?:string,kind:ChatKind='topics')=>researchBrowser<{id:string;status:string}>(`${topic(id,kind)}/control`,post({action,config_id}));
export const approveCodexPlan=(id:string,planId:string,config_id:string,key?:string,autoVerify=false)=>researchBrowser<{plan_id:string;status:string}>(`${topic(id)}/plans/${encodeURIComponent(planId)}/approve`,post({config_id,auto_verify:autoVerify},key));
export const commandCodex=(action:'login'|'logout'|'refresh')=>researchBrowser<{id:string;status:string}>('/api/research/codex/commands',post({action}));
export const getCodexCommand=(id:string)=>researchBrowser<CommandResult>(`/api/research/codex/commands/${encodeURIComponent(id)}`);
