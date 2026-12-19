import {API_BASE,readApiError} from './client';
import {browserSession,researchBrowser} from './research-browser';
import type {ContextSearchFilters,ContextScope,ContextReference,ContextKind,ResearchContext,ContextObjectPage,ContextFile,ContextFileContent,ResearchDocument} from '@/types/research-context';
const root='/api/research/context';
const scopePath=(scope:ContextScope)=>`${root}/${scope.kind}/${encodeURIComponent(scope.id)}`;
const fileScope=(scope?:ContextScope)=>scope?new URLSearchParams({scope_kind:scope.kind,scope_id:scope.id}).toString():'';
const filePath=(id:string)=>`/api/research/context-files/${encodeURIComponent(id)}`;
function write(body:unknown,key:string,method='POST'):RequestInit{return {method,headers:{'Idempotency-Key':key},body:JSON.stringify(body)};}
export const getResearchContext=(scope:ContextScope)=>researchBrowser<ResearchContext>(scopePath(scope));
export const updateResearchContext=(scope:ContextScope,revision:number,references:ContextReference[],key:string)=>researchBrowser<ResearchContext>(scopePath(scope),write({revision,references},key,'PUT'));
export const searchContextObjects=(kind:Exclude<ContextKind,'file'>,q='',offset=0,filters:ContextSearchFilters={})=>{
 const params=new URLSearchParams({kind,q,offset:String(offset),limit:'20'});
 for(const [key,value] of Object.entries(filters))if(value!==undefined)params.set(key,key==='selected'?JSON.stringify(value):String(value));
 return researchBrowser<ContextObjectPage>(`${root}/objects?${params}`);
};
export const getContextFile=(id:string,scope?:ContextScope)=>researchBrowser<ContextFile>(`${filePath(id)}?${fileScope(scope)}`);
export const uploadContextFile=(file:File,key:string)=>{const body=new FormData();body.append('file',file);return researchBrowser<ContextFile>('/api/research/context-files',{method:'POST',headers:{'Idempotency-Key':key},body});};
export const retryContextFile=(id:string,key:string,scope?:ContextScope)=>researchBrowser<ContextFile>(`${filePath(id)}/retry?${fileScope(scope)}`,write({},key));
export const readContextFile=(id:string,options:{page?:number;sheet?:string;offset?:number;q?:string}={},scope?:ContextScope)=>researchBrowser<ContextFileContent>(`${filePath(id)}/content?${new URLSearchParams(Object.entries({...options,limit:100,...(scope?{scope_kind:scope.kind,scope_id:scope.id}:{})}).map(([key,value])=>[key,String(value)]))}`);
async function fileBlob(path:string):Promise<Blob>{const {csrf_token}=await browserSession();const result=await fetch(`${API_BASE}${path}`,{credentials:'include',headers:{'X-Research-CSRF':csrf_token}});if(!result.ok)throw await readApiError(result,path);return result.blob();}
export const previewContextImage=(id:string,page:number,scope?:ContextScope)=>fileBlob(`${filePath(id)}/pages/${page}?${fileScope(scope)}`);
export const downloadContextFile=(id:string,scope?:ContextScope)=>fileBlob(`${filePath(id)}/download?${fileScope(scope)}`);
export const getResearchDocument=(scope:ContextScope,id:string,revision?:number)=>researchBrowser<ResearchDocument>(`${scopePath(scope)}/documents/${encodeURIComponent(id)}${revision?`?revision=${revision}`:''}`);
export const createResearchDocument=(scope:ContextScope,input:Pick<ResearchDocument,'kind'|'title'|'content'> & Partial<Pick<ResearchDocument,'language'|'sources'>>,key:string)=>researchBrowser<ResearchDocument>(`${scopePath(scope)}/documents`,write(input,key));
export const updateResearchDocument=(scope:ContextScope,id:string,input:Pick<ResearchDocument,'title'|'content'|'sources'> & {base_revision:number;language?:string|null},key:string)=>researchBrowser<ResearchDocument>(`${scopePath(scope)}/documents/${encodeURIComponent(id)}`,write(input,key,'PUT'));

export const readResearchContext=<T=unknown>(scope:ContextScope,reference:ContextReference,offset=0,section?:string)=>researchBrowser<{reference:ContextReference;content:T}>(`${scopePath(scope)}/read`,{method:'POST',body:JSON.stringify({reference,offset,limit:100,section})});
