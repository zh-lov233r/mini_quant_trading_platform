import type {Exploration} from '@/types/exploration';

export function scalarParams(item:Exploration){
  const params:Record<string,number>={};
  function visit(value:unknown,key:string){
    if(typeof value==='number'&&Number.isFinite(value))params[key]=value;
    if(value && typeof value==='object' && !Array.isArray(value)){
      for(const [field,v] of Object.entries(value)) visit(v,key?key+'.'+field:field);
    }
  }
  for(const [name,values] of Object.entries(item.params)){
    if(!['universe','metadata','execution'].includes(name))visit(values,name);
  }
  if(item.strategy==='support_resistance'){
    params['signal.zone_half_width_atr']=params['lab.width']??params['signal.support_width']??params['signal.zone_half_width_atr'];
    delete params['lab.width'];delete params['signal.support_width'];
  }
  return params;
}
export function state(item:Exploration){
  if(item.status==='queued'||item.status==='running')return 'running';
  if(item.status!=='completed')return 'incomplete';
  return item.stale||item.force_reason?'review':item.decision;
}

export function compareMetric(metric:string){
  const ascending=metric==='max_drawdown'||metric==='elapsed_ms';
  return (a:Exploration,b:Exploration)=>{
    const left=a.metrics[metric],right=b.metrics[metric];
    if(left==null)return right==null?0:1;
    if(right==null)return -1;
    return ascending?left-right:right-left;
  };
}

export const originOf=(item:Exploration)=>item.source==='direct'&&item.topic_id&&
  process.env.NEXT_PUBLIC_CODEX_TOPIC_IDS?.split(',').map(s=>s.trim()).includes(item.topic_id)?'codex':item.source;

export const windowOf=({conditions:c}:Exploration)=>c.start+' → '+c.end;
export const costOf=({conditions:c}:Exploration)=>`${c.commission} / ${c.slippage} bp · $${c.minimum}`;

export function grid(items:Exploration[],x:string,y:string){
  const columns=new Set<number>(),rows=new Set<number>(),cells=new Map<string,Exploration[]>();
  let missing=0;
  for(const item of items){
    const p=scalarParams(item),a=p[x],b=p[y];
    if(!Number.isFinite(a)||!Number.isFinite(b)){missing++;continue;}
    columns.add(a);rows.add(b);
    const key=a+':'+b;
    const list=cells.get(key)??[];
    list.push(item);cells.set(key,list);
  }
  const sorted=(values:Set<number>)=>Array.from(values).sort((a,b)=>a-b);
  return {columns:sorted(columns),rows:sorted(rows),cells,missing};
}
