import type {CatalogItem,BacktestEquityPoint} from '@/types/backtest';
import {toTradeDateKey} from '@/utils/tradingDate';

export function catalogHref(item:CatalogItem,origin:'home'|'directory'|'topic'){
  const {topic_id,experiment_id,run_id}=item;
  if(origin==='topic' && run_id) return '/backtests/'+run_id;
  if(origin==='directory' && run_id) return '/backtests?run='+run_id;
  if(item.source==='manual' && run_id) return '/backtests?run='+run_id;
  if(topic_id){
    const query=new URLSearchParams({tab:'evidence'});
    if(experiment_id)query.set('experiment',experiment_id);
    if(run_id)query.set('run',run_id);
    return '/research/'+encodeURIComponent(topic_id)+'?'+query;
  }
  if(run_id)return '/backtests?run='+run_id;
  return experiment_id?'/research/experiments/'+experiment_id:'/backtest-tasks';
}

export function curveSelection<T>(sorted:T[],manual:T[]|null){
  return manual ?? sorted.slice(0,5);
}

export type CurveAxis = 'session' | 'calendar';
export interface ReturnPoint { x:number; y:number; date:string }

export function returns(points:BacktestEquityPoint[],initial:number|null,axis:CurveAxis='calendar'):ReturnPoint[] {
  if(!initial || initial<=0)return [];
  return points.flatMap(p=>{
    const date=toTradeDateKey(p.ts);
    if(!date || !Number.isFinite(p.equity))return [];
    const x=axis==='session'?p.trading_day:Date.parse(date);
    return x==null?[]:[{x,y:(p.equity/initial-1)*100,date}];
  });
}

export function trialColor(id:string){
  let hash=0;
  for(const ch of id)hash=(Math.imul(hash,31)+ch.charCodeAt(0))>>>0;
  return `hsl(${Math.round((hash*137.508)%360)} 72% 59%)`;
}

export function trialLabel(row:CatalogItem,zh:boolean){
  const candidate=row.candidate_number==null?'':(zh?'候选 ':'Candidate ')+row.candidate_number+' · ';
  return candidate+(zh?'试验 ':'Trial ')+'#'+(row.ordinal!+1);
}
export function groupExperiments(items:CatalogItem[]){
  const groups=new Map<string,CatalogItem[]>();
  for(const item of items){
    const id=item.topic_id||'';
    if(!groups.has(id))groups.set(id,[]);
    groups.get(id)!.push(item);
  }
  return Array.from(groups.entries());
}
export function pct(value:number|null){
  return value==null?'—':(value*100).toFixed(2)+'%';
}

// Native strategies group parameters under signal, execution, risk and universe.
function parameterFields(params:Record<string,unknown>,prefix=''):Record<string,string> {
  const fields:Record<string,string>={};
  for(const [key,value] of Object.entries(params)){
    const path=prefix+key;
    if(value && typeof value==='object' && !Array.isArray(value)){
      Object.assign(fields,parameterFields(Object.fromEntries(Object.entries(value)),path+'.'));
    }else fields[path]=JSON.stringify(value);
  }
  return fields;
}
export function parameterDifferences(params:CatalogItem['params'],keys:string[]){
  const fields=parameterFields(params||{});
  return keys.map(k=>k+'='+(fields[k]??'—')).join(' · ');
}

export function conditions(row:{sample_kind?:string|null;cost_scenario?:string|null},zh:boolean){
  const names:Record<string,string>=zh
    ? {in_sample:'样本内',out_of_sample:'样本外',base:'基础成本',stress:'压力成本'}
    : {in_sample:'In sample',out_of_sample:'Out of sample',base:'Base cost',stress:'Stress cost'};
  return [row.sample_kind,row.cost_scenario].map(k=>k&&(names[k]||k)).filter(Boolean).join(' · ');
}
