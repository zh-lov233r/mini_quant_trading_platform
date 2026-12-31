import {useI18n} from '@/i18n/provider';
import {useCallback,useEffect,useMemo,useState} from 'react';
import {getCatalog} from '@/api/backtests';
import {readPreference,usePreference,writePreference} from '@/components/workspace/preferences';
import {SelectControl} from '@/components/workspace/SelectControl';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import Link from '@/components/workspace/WorkspaceLink';
import type {CatalogItem,CatalogSort} from '@/types/backtest';
import {useBench,QueryState,Pager} from './BacktestDirectory';
import ExperimentChart from './ExperimentChart';
import {catalogHref,curveSelection,pct,conditions,parameterDifferences,trialLabel} from './catalog';
import s from './Workbench.module.css';

const columns=['ordinal','total_return','annualized_return','max_drawdown','win_rate','payoff_ratio','capital_utilization','sharpe'] as const;
const pageSize=25;

function savedChoices(key:string):string[]|null{
  try{
    const ids:unknown=JSON.parse(readPreference(key)||'null');
    return Array.isArray(ids)&&ids.every(id=>typeof id==='string')?ids:null;
  }catch{return null;}
}

export default function ExperimentCompare({id}:{id:string}){
  const zh=useI18n().locale==='zh-CN',m=useBench();
  const key='compare.'+id;
  const [sort,setSort]=usePreference<CatalogSort>(key+'.sort','total_return',v=>columns.includes(v));
  const [descending,setDescending]=usePreference<boolean>(key+'.descending',true);
  const [offset,setOffset]=usePreference<number>(key+'.offset',0,v=>v>=0&&Number.isSafeInteger(v)&&v%pageSize===0);
  const [scenario,setScenario]=usePreference<number>(key+'.scenario',-1,v=>v>=-1&&Number.isSafeInteger(v));
  const [manual,setManual]=useState(()=>savedChoices(key+'.trials'));
  useEffect(()=>writePreference(key+'.trials',manual?JSON.stringify(manual):null),[key,manual]);

  // Refresh the full ranking and the visible page together when any trial is active.
  const q=useResearchQuery(useCallback(async()=>{
    const filters={experiment_id:id,compare:true,scenario:scenario<0?undefined:scenario,sort,descending};
    const page=await getCatalog({...filters,offset,limit:pageSize});
    const top=offset?(await getCatalog({...filters,limit:5})).items:page.items;
    return {...page,top};
  },[id,scenario,sort,descending,offset]),data=>data.active_count===0,true,{refreshOnVisible:true});
  const page=q.data;
  useEffect(()=>{
    if(page&&offset>=page.total&&offset)setOffset(0);
  },[offset,page,setOffset]);

  // A hand-picked trial can be in any scenario or page. Fetch only the missing IDs.
  const missing=useMemo(()=>{
    const ids=new Set(manual);
    for(const row of [...page?.top||[],...page?.items||[]])if(row.trial_id)ids.delete(row.trial_id);
    return [...ids];
  },[manual,page]);
  const extra=useResearchQuery(useCallback(async()=>{
    const found:CatalogItem[]=[];
    for(let i=0;i<missing.length;i+=100){
      const result=await getCatalog({experiment_id:id,trial_ids:missing.slice(i,i+100),limit:100});
      found.push(...result.items);
    }
    return found;
  },[id,missing]),()=>true,!!page&&missing.length>0);
  const selected=useMemo(()=>{
    const rows=new Map([...extra.data||[],...page?.top||[],...page?.items||[]].map(r=>[r.trial_id,r]));
    return curveSelection(page?.top||[],manual?.flatMap(id=>rows.get(id)??[])??null);
  },[page,extra.data,manual]);
  const selectedIds=manual??selected.flatMap(row=>row.trial_id??[]);
  function remove(id:string){setManual(selectedIds.filter(t=>t!==id));}
  function order(k:CatalogSort){
    setOffset(0);setSort(k);
    setDescending(k===sort?!descending:k!=='ordinal'&&k!=='max_drawdown');
  }
  const first=page?.top[0];
  const activeGroup=page?.groups.find(g=>g.ordinal===scenario)??page?.groups[0];
  return <div className={s.compare}>
    <header><div><small>{first?.topic_title===first?.experiment_name?m.compare:first?.topic_title}</small><h2>{first?.experiment_name||m.compare}</h2></div>
      <div className={s.actions}>{manual?m.custom:m.auto}<button onClick={()=>setManual(null)}>{m.reset}</button></div></header>
    <QueryState query={q}>
      {page&&<>
        <div className={s.scenario}>
          {activeGroup&&<label>{m.scenario}
            <SelectControl aria-label={m.scenario} value={String(activeGroup.ordinal)}
              options={page.groups.map(g=>({value:String(g.ordinal),label:<span className={s.scenarioText}>
                <span>{conditions(g,zh)} ({g.total})</span> <span>{g.window_start} – {g.window_end}</span>
              </span>}))}
              onValueChange={value=>{setScenario(Number(value));setOffset(0);}}/>
          </label>}
          {page.active_count>0&&<span role="status">{m.activity} · {page.active_count}</span>}
        </div>
        <div className={s.card}>{extra.error?<p role="alert">{extra.error} <button onClick={extra.refresh}>{m.retry}</button></p>:
          missing.length&&!extra.data?<p className={s.note}>{m.loading}</p>:
          <ExperimentChart storageKey={key} items={selected} remove={remove}/>}</div>
        <p className={s.note}>{m.compareHint} {m.hint}</p>
        <div className={s.table} tabIndex={0} role="region" aria-label={m.compare}>
          <table><thead><tr>
            {columns.map(k=><th key={k} scope="col" aria-sort={sort===k?descending?'descending':'ascending':'none'}>
              <button onClick={()=>order(k)}>{k==='ordinal'?m.group:m[k]} {k===sort?descending?'↓':'↑':'↕'}</button></th>)}
            <th scope="col">{m.params}</th>
          </tr></thead><tbody>{page.items.map(r=>{
            const title=trialLabel(r,zh);
            return <tr key={r.trial_id}>
              <td><input type="checkbox" aria-label={title} checked={selectedIds.includes(r.trial_id!)}
                onChange={e=>e.target.checked?setManual([...selectedIds,r.trial_id!]):remove(r.trial_id!)}/>
                <Link href={catalogHref(r,'directory')} title={r.run_id?title:m.evidence}>
                  {title}
                </Link>{!r.run_id&&<small>{m.evidence}</small>}
              </td>
              <td>{pct(r.total_return)}</td><td>{pct(r.annualized_return)}</td><td>{pct(r.max_drawdown)}</td>
              <td>{pct(r.win_rate)}</td><td>{r.payoff_ratio?.toFixed(2)??'—'}</td>
              <td>{pct(r.capital_utilization)}</td><td>{r.sharpe?.toFixed(2)??'—'}</td>
              <td><details><summary>{parameterDifferences(r.params,page.differing_params)||m.same}</summary>
                <pre className={s.params}>{JSON.stringify(r.params,null,2)}</pre></details></td>
            </tr>;
          })}</tbody></table>
        </div>
        <Pager total={page.total} offset={offset} setOffset={setOffset} size={pageSize}/>
      </>}
    </QueryState>
  </div>;
}
