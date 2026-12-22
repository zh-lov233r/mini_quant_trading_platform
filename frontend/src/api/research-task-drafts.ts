import type {ContextReference} from '@/types/research-context';
import {researchBrowser} from './research-browser';
import type {ResearchTaskDraft,ResearchTaskProposal,StartResearchInput,ResearchDiscussionStarted,ResearchDraftWorkspace,ResearchDraftScope} from '@/types/research-task-drafts';
import type {ConfigurationInput,CodexConfiguration,TurnPage} from '@/types/codex';
const project=(id:string)=>`/api/research/projects/${encodeURIComponent(id)}`;
const draft=(projectId:string,draftId:string)=>`${project(projectId)}/drafts/${encodeURIComponent(draftId)}`;
export const researchDraftPath=(scope:ResearchDraftScope)=>draft(scope.projectId,scope.draftId);
function write(body:unknown,key:string,method='POST'):RequestInit{return {method,headers:{'Idempotency-Key':key},body:JSON.stringify(body)};}
export const startResearchDiscussion=(input:StartResearchInput,key:string)=>researchBrowser<ResearchDiscussionStarted>('/api/research/projects/start',write(input,key));
export const assignResearchDraft=(scope:ResearchDraftScope,project_id:string,previous_project_id:string,key:string)=>researchBrowser<ResearchTaskDraft>(`${researchDraftPath(scope)}/project`,write({project_id,previous_project_id},key,'PATCH'));
export const getResearchTaskDraft=(projectId:string,draftId:string)=>researchBrowser<ResearchTaskDraft>(draft(projectId,draftId));
export const updateResearchTaskDraft=(projectId:string,draftId:string,revision:number,proposal:ResearchTaskProposal,key:string)=>researchBrowser<ResearchTaskDraft>(draft(projectId,draftId),write({revision,proposal},key,'PATCH'));
export const getResearchDraftWorkspace=(scope:ResearchDraftScope)=>researchBrowser<ResearchDraftWorkspace>(`${researchDraftPath(scope)}/workspace`);
export const getResearchDraftMessages=(scope:ResearchDraftScope,offset=0)=>researchBrowser<TurnPage>(`${researchDraftPath(scope)}/messages?limit=10&offset=${offset}`);
export const sendResearchDraftMessage=(scope:ResearchDraftScope,text:string,config_id:string,key:string,context_references?:ContextReference[],context_revision?:number)=>researchBrowser<{id:string;status:string}>(`${researchDraftPath(scope)}/messages`,write({text,config_id,context_references,context_revision},key));
export const configureResearchDraft=(scope:ResearchDraftScope,configuration:ConfigurationInput,key=crypto.randomUUID())=>researchBrowser<CodexConfiguration>(`${researchDraftPath(scope)}/configuration`,write(configuration,key));
export const controlResearchDraft=(scope:ResearchDraftScope,action:'stop'|'retry'|'pause'|'resume'|'external'|'platform',config_id?:string,turn_id?:string,key=crypto.randomUUID())=>researchBrowser<{id:string;status:string}>(`${researchDraftPath(scope)}/control`,write({action,config_id,turn_id},key));
