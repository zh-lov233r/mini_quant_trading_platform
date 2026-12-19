import {API_BASE,readApiError} from './client';
import {browserSession,researchBrowser} from './research-browser';
import type {ContextFileContent} from '@/types/research-context';
import type {KnowledgePage,KnowledgeItem,KnowledgeDetail,KnowledgeContent,KnowledgeKind,KnowledgeStatus,KnowledgeAsset,KnowledgeJob,KnowledgeConfiguration,ExtractionConfig,HistoryCandidate} from '@/types/knowledge';
const base='/api/knowledge';
const write=(method:string,body:unknown,key=crypto.randomUUID()):RequestInit=>({method,headers:{'Idempotency-Key':key},body:JSON.stringify(body)});
export function listKnowledge(options:{q?:string;kind?:KnowledgeKind;status?:KnowledgeStatus;sourceProjectId?:string;strategyType?:string;offset?:number}={}){
 const query=new URLSearchParams({limit:'20',offset:String(options.offset??0)});
 for(const [key,value] of Object.entries({q:options.q,kind:options.kind,status:options.status,source_project_id:options.sourceProjectId,strategy_type:options.strategyType}))if(value)query.set(key,value);
 return researchBrowser<KnowledgePage>(`${base}/items?${query}`,{method:'GET'});
}
export const getKnowledge=(id:string,revision?:number)=>researchBrowser<KnowledgeDetail>(`${base}/items/${encodeURIComponent(id)}${revision===undefined?'':`?revision=${revision}`}`,{method:'GET'});
export const getKnowledgeRevisions=(id:string,offset=0)=>researchBrowser<KnowledgePage<KnowledgeItem>>(`${base}/items/${encodeURIComponent(id)}/revisions?limit=20&offset=${offset}`,{method:'GET'});
export const createKnowledge=(kind:KnowledgeKind,content:KnowledgeContent)=>researchBrowser<KnowledgeDetail>(`${base}/items`,write('POST',{kind,...content}));
export const editKnowledge=(id:string,base_revision:number,content:KnowledgeContent)=>researchBrowser<KnowledgeDetail>(`${base}/items/${encodeURIComponent(id)}`,write('PUT',{base_revision,...content}));
export const reviewKnowledge=(item:KnowledgeDetail,decision:'approve'|'reject',reason:string)=>researchBrowser<KnowledgeDetail>(`${base}/items/${encodeURIComponent(item.id)}/revisions/${item.revision}/review`,write('POST',{decision,expected_source_fingerprint:item.source_fingerprint,reason}));
export const withdrawKnowledge=(item:KnowledgeDetail,reason:string)=>researchBrowser<KnowledgeDetail>(`${base}/items/${encodeURIComponent(item.id)}/withdraw`,write('POST',{revision:item.current_revision,reason}));
export const getKnowledgeConfig=()=>researchBrowser<KnowledgeConfiguration>(`${base}/config`,{method:'GET'});
export const saveKnowledgeConfig=(config:ExtractionConfig)=>researchBrowser<KnowledgeConfiguration>(`${base}/config`,write('PUT',config));
export async function uploadKnowledgeAsset(file:File,key=crypto.randomUUID()){const body=new FormData();body.append('file',file);return researchBrowser<KnowledgeAsset>(`${base}/assets`,{method:'POST',headers:{'Idempotency-Key':key},body});}
export const getKnowledgeAsset=(id:string)=>researchBrowser<KnowledgeAsset>(`${base}/assets/${encodeURIComponent(id)}`,{method:'GET'});
export const previewKnowledgeAsset=(id:string,page=1,sheet='',offset=0)=>researchBrowser<ContextFileContent>(`${base}/assets/${encodeURIComponent(id)}/preview?${new URLSearchParams({page:String(page),sheet,offset:String(offset),limit:'100'})}`,{method:'GET'});
export async function previewKnowledgePage(id:string,page:number){const path=`${base}/assets/${encodeURIComponent(id)}/pages/${page}`,{csrf_token}=await browserSession();const result=await fetch(`${API_BASE}${path}`,{credentials:'include',headers:{'X-Research-CSRF':csrf_token}});if(!result.ok)throw await readApiError(result,path);return result.blob();}
export const extractKnowledgeDocument=(asset_id:string,title:string,selected_pages:number[],key?:string)=>researchBrowser<KnowledgeJob>(`${base}/documents`,write('POST',{asset_id,title,selected_pages},key));
export const getKnowledgeJobs=(offset=0,projectId?:string)=>researchBrowser<KnowledgePage<KnowledgeJob>>(`${base}/jobs?limit=20&offset=${offset}${projectId?`&project_id=${encodeURIComponent(projectId)}`:''}`,{method:'GET'});
export const controlKnowledgeJob=(id:string,action:'pause'|'resume'|'retry')=>researchBrowser<KnowledgeJob>(`${base}/jobs/${encodeURIComponent(id)}/control`,write('POST',{action}));
export const getKnowledgeHistoryCandidates=(offset=0,projectId?:string)=>researchBrowser<KnowledgePage<HistoryCandidate>>(`${base}/history-candidates?limit=20&offset=${offset}${projectId?`&project_id=${encodeURIComponent(projectId)}`:''}`,{method:'GET'});
export const scanKnowledgeHistory=(topic_ids:string[],project_id?:string,key?:string)=>researchBrowser<KnowledgeJob>(`${base}/history-scans`,write('POST',{topic_ids,project_id:project_id??null,limit:topic_ids.length},key));
