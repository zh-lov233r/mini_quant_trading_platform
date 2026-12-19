import http from './client';
import {researchBrowser} from './research-browser';
import type {ProjectInput,ResearchProject,ProjectPage,ProjectDetail,SummaryPage,ProjectSummary,ProjectEvidencePage} from '@/types/research-projects';
const base='/api/research/projects';
function write(body:unknown,key:string,method='POST'):RequestInit {return {method,headers:{'Idempotency-Key':key},body:JSON.stringify(body)};}
export const listProjects=(q='',archived=false,offset=0,limit=20)=>http<ProjectPage>(`${base}?${new URLSearchParams({q,archived:String(archived),offset:String(offset),limit:String(limit)})}`,{method:'GET'});
export const getProject=(id:string)=>http<ProjectDetail>(`${base}/${encodeURIComponent(id)}`,{method:'GET'});
export const createProject=(input:ProjectInput,key:string)=>researchBrowser<ResearchProject>(base,write(input,key));
export const updateProject=(id:string,input:ProjectInput&{revision:number;archived:boolean},key:string)=>researchBrowser<ResearchProject>(`${base}/${encodeURIComponent(id)}`,write(input,key,'PATCH'));
export const getProjectSummaries=(id:string,offset=0)=>http<SummaryPage>(`${base}/${encodeURIComponent(id)}/summaries?limit=10&offset=${offset}`,{method:'GET'});
export const selectProjectSummary=(id:string,summary_id:string,key:string)=>researchBrowser<ProjectSummary>(`${base}/${encodeURIComponent(id)}/summaries/current`,write({summary_id},key));
export const summarizeProject=(id:string,config_id:string,key:string)=>researchBrowser<{id:string;status:string}>(`${base}/${encodeURIComponent(id)}/summarize`,write({config_id},key));
export const getProjectEvidence=(id:string,offset=0)=>http<ProjectEvidencePage>(`${base}/${encodeURIComponent(id)}/evidence?limit=20&offset=${offset}`,{method:'GET'});

export function getProjectResearch(id:string,query:{q?:string;view?:'all'|'attention'|'running'|'completed';offset?:number;limit?:number;entryIds?:string[]}={}) {
 const params=new URLSearchParams({limit:String(query.limit??20)});
 if(query.entryIds)query.entryIds.forEach(value=>params.append('entry_ids',value));
 else {params.set('q',query.q||'');params.set('view',query.view||'all');params.set('offset',String(query.offset||0));}
 return http<import('@/types/research-projects').ResearchNavigationPage>(`${base}/${encodeURIComponent(id)}/research?${params}`,{method:'GET'});
}
