import {useCallback,useState,type ReactNode} from 'react';
import {getCatalog,type CatalogFilters} from '@/api/backtests';
import Link from '@/components/workspace/WorkspaceLink';
import {useWorkspaceRouter} from '@/components/workspace/WorkspaceTabContext';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {benchMessages} from '@/i18n/messages/workbench';
import {researchStatus} from '@/i18n/messages/research';
import {useI18n} from '@/i18n/provider';
import type {CatalogItem,BacktestTaskSource} from '@/types/backtest';
import {catalogHref,conditions,groupExperiments,pct,trialLabel} from './catalog';
import s from './Workbench.module.css';

export const useBench=()=>benchMessages[useI18n().locale];
type Origin='home'|'directory'|'topic';
export function useCatalog({source,topic_id,experiment_id,run_id,sort,descending,offset,limit}:CatalogFilters,enabled=true){
  return useResearchQuery(useCallback(()=>getCatalog({source,topic_id,experiment_id,run_id,sort,descending,offset,limit}),
    [source,topic_id,experiment_id,run_id,sort,descending,offset,limit]),data=>!data.active_count&&!data.items.some(r=>r.status==='running'||r.status==='queued'),enabled);
}

export function QueryState({query,children}:{query:{data:{total:number}|null;error:string;refresh:()=>void};children:ReactNode}){
  const m=useBench();
  if(query.error)return <p role="alert" className={s.note}>{query.error} <button onClick={query.refresh}>{m.retry}</button></p>;
  if(!query.data?.total)return <p className={s.note}>{query.data?m.empty:m.loading}</p>;
  return <>{children}</>;
}

export function Pager({total,offset,setOffset,size}:{total:number;offset:number;setOffset:(n:number)=>void;size:number}){
  return total>size?<div className={s.pager}>
    <button disabled={!offset} onClick={()=>setOffset(offset-size)}>‹</button>
    {offset+1}–{Math.min(offset+size,total)} / {total}
    <button disabled={offset+size>=total} onClick={()=>setOffset(offset+size)}>›</button>
  </div>:null;
}

export function RunLink({row:r,origin}:{row:CatalogItem;origin:Origin}){
  const {locale}=useI18n(),m=useBench(),router=useWorkspaceRouter();
  const name=r.ordinal!=null?`${trialLabel(r,locale==='zh-CN')} · ${conditions(r,locale==='zh-CN')}`:
    [r.strategy_name||r.experiment_name, r.source==='verification'?m.verification:'', r.run_id?.slice(0,6)].filter(Boolean).join(' · ');
  const active=!!r.run_id && [router.query.run,router.query.runId].includes(r.run_id);
  return <Link href={catalogHref(r,origin)} className={s.record} aria-current={active?'page':undefined}
    title={`${name} · ${r.window_start||'—'} – ${r.window_end||'—'}`}>
    <span className={s.line}><b>{name}</b><small>{r.status&&researchStatus(r.status,locale)}</small></span>
    {r.ordinal!=null&&<small className={s.runDates}>{r.window_start} – {r.window_end}</small>}
    <span className={s.metrics}>{!r.run_id&&r.total_return==null?m.evidence:<>
      <span title={m.total_return}>{origin==='home'&&m.total_return+' '}{pct(r.total_return)}</span><span title={m.max_drawdown}>{origin==='home'&&m.max_drawdown+' '}{pct(r.max_drawdown)}</span>
      <span title={m.sharpe}>{origin==='home'&&m.sharpe+' '}{r.sharpe?.toFixed(2)??'—'}</span>
    </>}</span>
  </Link>;
}

export function Runs({experiment,origin,source}:{experiment?:string;origin:Origin;source?:BacktestTaskSource}){
  const [offset,setOffset]=useState(0),size=20;
  const q=useCatalog({experiment_id:experiment,source,offset,limit:size}),m=useBench();
  return <QueryState query={q}>
    <div className={s.metrics}><span>{m.total_return}</span><span>{m.max_drawdown}</span><span>{m.sharpe}</span></div>
    {q.data?.items.map(r=><RunLink key={r.trial_id||r.run_id||r.evidence_id} row={r} origin={origin}/>)}
    <Pager total={q.data?.total||0} size={size} offset={offset} setOffset={setOffset}/>
  </QueryState>;
}

export function ExperimentRow({item,home=false}:{item:CatalogItem;home?:boolean}){
  const [open,setOpen]=useState(false),m=useBench(),router=useWorkspaceRouter();
  const id=item.experiment_id!;
  const title=item.experiment_name||m.experiment+' '+id.slice(0,6);
  const duplicate=title===item.topic_title;
  const text=<><span className={s.line}><b>{duplicate&&!home?m.experiment+' · '+item.requested_at.slice(0,10):title}</b><small>{item.completed} / {item.count}</small></span>{home&&<small>{duplicate?m.research+' · '+item.requested_at.slice(0,10):item.topic_title}</small>}</>;
  return <div className={s.group}>
    <div className={s.line}>
      <button className={s.arrow} aria-label={m.results+' '+title} aria-expanded={open} onClick={()=>setOpen(!open)}>{open?'▾':'▸'}</button>
      {home?<button className={s.name} aria-expanded={open} onClick={()=>setOpen(!open)}>{text}</button>:
        <Link className={s.name} title={title} aria-current={router.query.experiment===id?'page':undefined} href={'/backtests?experiment='+id}>{text}</Link>}
    </div>
    {open&&<Runs experiment={id} origin={home?'home':'directory'}/>}
  </div>;
}

function ResearchGroups(){
  const q=useResearchQuery(useCallback(async()=>{
    const page=await getCatalog({source:'research',limit:200});
    while(page.items.length<page.total){
      const next=await getCatalog({source:'research',offset:page.items.length,limit:200});
      if(!next.items.length)break;
      page.items.push(...next.items);
    }
    return page;
  },[]),data=>!data.items.some(r=>r.status==='running'||r.status==='queued'),true,{refreshOnVisible:true}),m=useBench();
  return <QueryState query={q}>{groupExperiments(q.data?.items||[]).map(([id,rows])=>
    <details key={id} open className={s.topic}><summary title={rows[0].topic_title||m.untitled}>
      {rows[0].topic_title||m.untitled} · {rows.reduce((n,r)=>n+(r.count||0),0)}
    </summary>{rows.map(r=><ExperimentRow key={r.experiment_id} item={r}/>)}</details>)}</QueryState>;
}

function Source({source}:{source:BacktestTaskSource}){
  const [open,setOpen]=useState(source==='research'),m=useBench();
  return <section><button className={s.source} aria-expanded={open} onClick={()=>setOpen(!open)}>{open?'▾':'▸'} {m[source]}</button>
    {open&&(source==='research'?<ResearchGroups/>:<Runs source={source} origin="directory"/>)}</section>;
}

export function BacktestDirectory(){
  return <div className={s.directory}><Source source="research"/><Source source="manual"/><Source source="verification"/></div>;
}
