import http, {API_BASE} from './client';
import {researchBrowser} from './research-browser';
import type {Action, Exploration, RetentionSelection} from '@/types/exploration';

const path='/api/research/explorations';
export const listExplorations=()=>http<Exploration[]>(path,{method:'GET'});
export const explorationReportUrl=(key:string,anchor?:string)=>
  `${API_BASE}${path}/${encodeURIComponent(key)}/report${anchor?'#'+encodeURIComponent(anchor):''}`;
export const retainExploration=(experimentId:string,selection:RetentionSelection)=>
  researchBrowser<boolean>(`${path}/${encodeURIComponent(experimentId)}/retention`,{method:'POST',body:JSON.stringify(selection)});
export const reviewExploration=(key:string,action:Action,reason:string)=>
  researchBrowser<boolean>(`${path}/${key}/review`,{method:'POST',body:JSON.stringify({action,reason:reason.trim()||null})});
