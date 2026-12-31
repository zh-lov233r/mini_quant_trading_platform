import {type ReactNode,useMemo,useState} from 'react';
import AppShell from '@/components/AppShell';
import Link from '@/components/workspace/WorkspaceLink';
import {Button,buttonClassName} from '@/components/workspace/Button';
import {SelectControl} from '@/components/workspace/SelectControl';
import {DateRange} from '@/components/workspace/DateRange';
import {useI18n} from '@/i18n/provider';
import {explorationMessages} from '@/i18n/messages/exploration';
import {explorationReportUrl,listExplorations,reviewExploration,retainExploration} from '@/api/explorations';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import type {Action,Decision,Exploration,OfflineSource,RetentionScope} from '@/types/exploration';
import {compareMetric,costOf,grid,originOf,scalarParams,state,windowOf} from '@/utils/exploration';
import {getStrategyTemplateCopy,isStrategyType} from '@/utils/strategy';
import s from '@/components/research/Exploration.module.css';

const distinct=(items:string[])=>Array.from(new Set(items));
const percent=(n:number|null)=>n==null?'—':(100*n).toFixed(2)+'%';
const value=(key:string,n:number)=>key.endsWith('_pct')?percent(n):String(n);
const batches=(r:Exploration)=>r.origins.map(o=>o.batch);
const offline=(source:string):source is OfflineSource=>source==='srlab'||source==='native_sweep';
const strategyName=(kind:string,locale:string)=>isStrategyType(kind)?getStrategyTemplateCopy(kind,locale).label:kind;
const initial={strategy:'',source:'',batch:'',window:'',cost:'',status:'',validity:'',search:''};
const size=16;
const decisions:Decision[]=['pending','keep','reject','review'];
const axesDefault=['signal.min_strength_score','risk.risk_per_trade_pct'];

function LabReport({row}:{row:Exploration}){
  const {locale}=useI18n(),m=explorationMessages[locale];
  const [notice,setNotice]=useState('');
  const [file,anchor]=(row.screening?.evidence||row.origins.at(-1)?.path||'').split('#',2);
  if(!file)return null;
  async function copy(){
    try{await navigator.clipboard.writeText(file);setNotice(m.copied);}
    catch{setNotice(m.copyFailed);}
  }
  return <div className={s.line}>
    {row.key&&/(?:^|[\\/])(?:report\.html|report\.md|findings\.md|结果\.md)$/.test(file)&&<a className={buttonClassName()} href={explorationReportUrl(row.key,anchor)}
      target="_blank" rel="noopener noreferrer">{m.report} ↗</a>}
    <Button onClick={()=>void copy()}>{m.copyPath}</Button>
    {notice&&<span role="status">{notice}</span>}
  </div>;
}

function Validation({row,detail=false}:{row:Exploration;detail?:boolean}){
  const {locale}=useI18n(),m=explorationMessages[locale];
  if(!offline(row.source))return null;
  const labels:Record<string,string>=m.validation;
  const validation=labels[row.audit?.validation??'unchecked']??m.validation.unchecked;
  if(row.source==='native_sweep'){
    const {trade_count,signal_count,elapsed_ms,native_ms,total_transaction_cost,benchmark_total_return,sharpe}=row.metrics;
    const time=(ms:number|null)=>ms==null?'—':ms.toLocaleString(locale,{maximumFractionDigits:2})+' ms';
    return <>
      <small>{validation} · {strategyName(row.strategy,locale)}</small>
      <small>{m.trades} {trade_count??'—'} · {m.elapsed} {time(elapsed_ms)}</small>
      {detail&&<small>{m.signals} {signal_count??'—'} · {m.nativeTime} {time(native_ms)} · {m.transactionCost} {total_transaction_cost?.toFixed(2)??'—'}
        {' · '}{m.benchmarkReturn} {percent(benchmark_total_return)} · {m.sharpe} {sharpe?.toFixed(2)??'—'}</small>}
    </>;
  }
  const {win,payoff,util}=row.metrics;
  return <small>{validation}
    {detail&&<> · {m.caveat}
      {win!=null&&<><br/>{m.win} {percent(win)} · {m.payoff} {payoff?.toFixed(2)??'—'} · {m.util} {percent(util)}</>}
    </>}
  </small>;
}

function Retention({row,rows,refresh}:{row:Exploration;rows:Exploration[];refresh:()=>Promise<void>}){
  const {locale}=useI18n(),m=explorationMessages[locale];
  const [scope,setScope]=useState<RetentionScope>('candidate');
  const [related,setRelated]=useState<string[]>([]);
  const [reason,setReason]=useState(''),[notice,setNotice]=useState(''),[saving,setSaving]=useState(false);
  const rules:Record<string,string>=m.retentionRules;
  const options=new Map<string,Exploration>();
  for(const other of rows)if(other.status==='completed'&&other.experiment_id===row.experiment_id&&other.candidate_id&&other.candidate_id!==row.candidate_id)
    options.set(other.candidate_id,other);
  async function retain(){
    if(!row.candidate_id||!row.experiment_id)return;
    setSaving(true);setNotice('');
    try{
      const ids=scope==='experiment'?[]:scope==='candidate'?[row.candidate_id]:[row.candidate_id,...related];
      await retainExploration(row.experiment_id,{scope,candidate_ids:ids,reason:reason.trim()});
      await refresh();setReason('');setNotice(m.saved);
    }catch(e){setNotice(String(e));}finally{setSaving(false);}
  }
  return <details>
    <summary>{m.retention} · {row.retention?.length??0}</summary>
    {row.retention?.map((item,i)=><p key={i}>{m.retentionSources[item.source]} · {item.source==='rule'||item.source==='system'?rules[item.reason]??item.reason:item.reason}</p>)}
    <small>{m.retainHint}</small>
    <div className={s.line}>
      <label>{m.scope}<SelectControl aria-label={m.scope} value={scope} onValueChange={v=>{if(v==='candidate'||v==='related'||v==='experiment')setScope(v);}}
        options={[{value:'candidate',label:m.candidate},{value:'related',label:m.related},{value:'experiment',label:m.experimentScope}]}/></label>
      <label className={s.grow}>{m.retainReason}<input value={reason} maxLength={500} onChange={e=>setReason(e.target.value)}/></label>
      <Button disabled={saving||!reason.trim()||(scope==='related'&&!related.length)} onClick={()=>void retain()}>{m.retain}</Button>
    </div>
    {scope==='related'&&<fieldset><legend>{m.related}</legend>{[...options].map(([id,item])=>{
      const params=scalarParams(item),base=scalarParams(row);
      return <label key={id}><input type="checkbox" checked={related.includes(id)} disabled={related.length>=99&&!related.includes(id)}
        onChange={e=>setRelated(e.target.checked?[...related,id]:related.filter(v=>v!==id))}/>
        {id.slice(0,8)} · {Object.entries(params).filter(([k,v])=>base[k]!==v).map(([k,v])=>k+' '+v).join(' · ')}</label>;
    })}</fieldset>}
    {notice&&<span role="status">{notice}</span>}
  </details>;
}

export function ExplorationDetail({row,rows,close,refresh,open}:{row:Exploration;rows:Exploration[];close:()=>void;refresh:()=>Promise<void>;open:(other:Exploration)=>void}){
  const {locale}=useI18n(),m=explorationMessages[locale];
  const [choice,setChoice]=useState<Decision>(row.manual&&row.decision!=='baseline'&&row.decision!=='missed'?row.decision:'pending');
  const [reason,setReason]=useState(row.manual?row.reason??'':'');
  const [busy,setBusy]=useState(false),[message,setMessage]=useState('');
  const replacementKey=row.audit?.superseded_by;
  const replacement=typeof replacementKey==='string'?rows.find(item=>item.key===replacementKey):undefined;
  async function save(action:Action){
    if(!row.key)return;
    setBusy(true);setMessage('');
    try{await reviewExploration(row.key,action,reason);await refresh();setMessage(m.saved);}
    catch(e){setMessage(String(e));}finally{setBusy(false);}
  }
  return <section id={'exploration-'+row.id} className={s.panel} aria-label={m.inspect}>
    <div className={s.line}><strong>{m.inspect} · {row.title}</strong><Button onClick={close}>{m.close}</Button></div>
    <div className={s.line}>
      {row.run_id&&<Link href={`/backtests/${row.run_id}`}>{m.run}</Link>}
      {row.experiment_id&&<Link href={`/research/experiments/${row.experiment_id}`}>{m.experiment}</Link>}
      {row.topic_id&&<Link href={`/research/${row.topic_id}?tab=evidence`}>{m.back}</Link>}
      {row.stale&&<span>{m.stale} · {m.old} · {m.previousDecision} {m.labels[row.decision]}</span>}
      {replacement&&<Button onClick={()=>open(replacement)}>{m.replacement}</Button>}
    </div>
    <Validation row={row} detail/>
    {row.metrics.closed!=null&&<small>{m.closed} · {row.metrics.closed}</small>}
    {row.status==='completed'&&[row.metrics.win,row.metrics.payoff,row.metrics.util].some(n=>n==null)&&
      <small>{row.metrics.closed===0 ? m.noCloses : row.metrics.win!=null&&row.metrics.payoff==null ? m.noPair : m.noStats}</small>}
    {row.candidate_id&&row.experiment_id&&row.status==='completed'&&<Retention row={row} rows={rows} refresh={refresh}/>}
    {offline(row.source)&&<small>{row.source==='native_sweep'?m.sweepHint:m.labHint}</small>}
    {row.origins.map(o=><small key={o.path}>{o.batch} · {o.name} · {o.path}</small>)}
    {row.audit?.reused_trial_id!=null&&<p>{m.used} · {String(row.audit.reused_trial_id)}</p>}
    {row.screening&&<div className={s.evidence}>
      <b>{m.evidence} · {m.methods[row.screening.source]} · {m.labels[row.screening.decision]}</b>
      <span>{row.screening.reason}</span><small>{row.screening.evidence}</small>
    </div>}
    {row.source==='srlab'&&<LabReport row={row}/>}
    {row.key&&<>
      <div className={s.line}>
        <label>{m.manual}<SelectControl aria-label={m.manual} value={choice} onValueChange={v=>setChoice(v as Decision)}
          options={decisions.map(d=>({value:d,label:d==='pending'?m.automatic:m.labels[d]}))}/></label>
        <label className={s.grow}>{m.reason}<input value={reason} maxLength={500} placeholder={m.reasonHint} onChange={e=>setReason(e.target.value)}/></label>
        <Button variant="primary" disabled={busy||(!reason.trim()&&['reject','review'].includes(choice))} onClick={()=>void save(choice)}>{m.save}</Button>
        {!offline(row.source)&&<Button disabled={busy||(!row.force_reason&&!reason.trim())} onClick={()=>void save(row.force_reason?'unforce':'force')}>{row.force_reason?m.undo:m.force}</Button>}
      </div>
      {!offline(row.source)&&<small>{m.hint} {row.force_reason}</small>}
      {message&&<span role="status">{message}</span>}
    </>}
    <div className={s.details}>{[[m.params,row.params],[m.context,{...row.conditions,id:row.id,key:row.key,ledger:row.ledger,audit:row.audit}]].map(([title,data])=>
      <details key={String(title)}><summary>{String(title)}</summary><pre>{JSON.stringify(data,null,2)}</pre></details>)}</div>
  </section>;
}

export default function ExplorationPage(){
  const {locale}=useI18n(),m=explorationMessages[locale];
  const query=useResearchQuery(listExplorations,data=>!data.some(r=>state(r)==='running'),true,{refreshOnVisible:true,pollMs:30000});
  const [filters,setFilters]=useState(initial),[axis,setAxis]=useState(axesDefault);
  const [cell,setCell]=useState(''),[selected,select]=useState(''),[page,setPage]=useState(0),[sort,setSort]=useState('total_return');
  const all=query.data??[];
  const record=all.find(r=>r.id===selected);
  const sourceNames:Record<string,string>=m.origins;
  const origin=(item:Exploration)=>sourceNames[originOf(item)]??item.source;
  const title=(r:Exploration)=>r.origins.find(o=>o.batch===filters.batch)?.name??r.title;
  const filtered=useMemo(()=> (query.data??[]).filter(r=>
    (!filters.strategy||filters.strategy===r.strategy)&&(!filters.source||filters.source===originOf(r))&&
    (!filters.batch||batches(r).includes(filters.batch))&&(!filters.window||filters.window===windowOf(r))&&
    (!filters.cost||filters.cost===costOf(r))&&(!filters.status||filters.status===state(r))&&
    (!filters.validity||filters.validity===(r.stale?'stale':'valid'))&&
    (!filters.search||JSON.stringify([r.title,r.origins,r.source,sourceNames[originOf(r)],r.strategy,strategyName(r.strategy,locale),r.id,r.run_id,r.reason,r.params,r.key]).toLowerCase().includes(filters.search.toLowerCase().trim()))
  ),[query.data,filters,locale,sourceNames]);
  const rejected=filtered.filter(r=>state(r)==='reject');
  const combination=(r:Exploration)=>JSON.stringify([r.strategy,r.params]);
  const fields=useMemo(()=>{
    const values=new Map<string,Set<number>>();
    for(const r of filtered)for(const [key,v] of Object.entries(scalarParams(r))){
      if(!Number.isFinite(v))continue;
      if(!values.has(key))values.set(key,new Set());
      values.get(key)!.add(v);
    }
    return [...values.keys()].filter(k=>values.get(k)!.size<=50).sort((a,b)=>values.get(b)!.size-values.get(a)!.size);
  },[filtered]);
  const x=fields.includes(axis[0])?axis[0]:fields[0];
  const y=fields.includes(axis[1])&&axis[1]!==x?axis[1]:fields.find(k=>k!==x)??'';
  const plot=useMemo(()=>grid(filtered,x,y),[filtered,x,y]);
  const matching=useMemo(()=>cell?plot.cells.get(cell)??[]:filtered,[cell,plot,filtered]);
  const ranks=[{value:'total_return',label:m.total},{value:'max_drawdown',label:m.dd},{value:'annualized_return',label:m.annual},
            {value:'win',label:m.win},{value:'payoff',label:m.payoff},{value:'util',label:m.util},
            {value:'trade_count',label:m.trades},{value:'elapsed_ms',label:m.elapsed}].map(option=>({
    ...option,disabled:!matching.some(row=>row.metrics[option.value]!=null),
  }));
  const activeSort=ranks.find(o=>o.value===sort&&!o.disabled)?.value??ranks.find(o=>!o.disabled)?.value??sort;
  const shown=useMemo(()=>[...matching].sort(compareMetric(activeSort)),[matching,activeSort]);
  const comparable=shown.filter(item=>item.metrics[activeSort]!=null).length;
  const current=Math.min(page,Math.max(0,Math.ceil(shown.length/size)-1));
  function reset(next=''){setCell(next);select('');setPage(0);}
  function open(row:Exploration){
    const index=shown.findIndex(r=>r.id===row.id);
    if(index<0){
      setFilters({...initial,search:row.id});setCell('');setPage(0);
    }else setPage(Math.floor(index/size));
    select(row.id);
    requestAnimationFrame(()=>document.getElementById('exploration-'+row.id)?.scrollIntoView({block:'nearest'}));
  }
  const windows:Record<string,ReactNode>={};
  for(const r of all){
    const {start,end}=r.conditions;
    windows[windowOf(r)]??=<DateRange start={start} end={end} separator="→"/>;
  }
  function filter(key:keyof typeof initial,options:string[],labels:Record<string,ReactNode>={}){
    return <label>{m[key]}<SelectControl aria-label={m[key]} value={filters[key]}
      onValueChange={value=>{
        if(key==='source')setAxis(value==='native_sweep'?[]:axesDefault);
        setFilters({...filters,[key]:value,...(key==='source'?{batch:''}:{})});reset();
      }}
      options={[{value:'',label:m.all},...distinct(options).map(value=>({value,label:labels[value]??value}))]}/></label>;
  }
  const names:Record<string,string>=m.axes;
  const axisSelect=(which:number)=><label>{which?m.rows:m.cols}<SelectControl aria-label={which?m.rows:m.cols} value={which?y:x}
    onValueChange={v=>{setAxis(which?[v===x?y:x,v]:[v,v===y?x:y]);reset();}}
    options={fields.map(value=>({value,label:names[value]??value}))}/></label>;
  const navigation=<div className={s.filters}>
    <Link className={buttonClassName()} href="/research">{m.back}</Link>
    <div className={s.line}><strong>{m.filter}</strong><Button variant="ghost" onClick={()=>{setFilters(initial);setAxis(axesDefault);reset();}}>{m.clear}</Button></div>
    <input type="search" aria-label={m.search} placeholder={m.search} value={filters.search} onChange={e=>{setFilters({...filters,search:e.target.value});reset();}}/>
    {filter('strategy',all.map(r=>r.strategy),Object.fromEntries(distinct(all.map(r=>r.strategy)).map(kind=>[kind,strategyName(kind,locale)])))}
    {filter('source',all.map(originOf),m.origins)}
    {filter('batch',all.filter(r=>!filters.source||originOf(r)===filters.source).flatMap(batches).sort().reverse())}
    {filter('window',Object.keys(windows).sort(),windows)}
    {filter('cost',all.map(costOf))}
    {filter('status',all.map(state),m.labels)}
    {filter('validity',['valid','stale'],{valid:m.valid,stale:m.stale})}
  </div>;
  return <AppShell title={m.title} navigation={navigation} contentMode="wide"
    actions={<Button disabled={query.loading} onClick={()=>void query.refresh()}>{m.refresh}</Button>}>
    <div className={s.root}>
      {query.error&&<p role="alert">{query.error}</p>}
      {!query.data&&!query.error?<p role="status">{m.loading}</p>:<>
      <div className={s.stats}>
        {[[m.count,filtered.length],[m.unique,new Set(filtered.map(combination)).size],
          [m.reused,filtered.reduce((sum,r)=>sum+Number(!!r.audit?.reused_trial_id)+Math.max(0,r.origins.length-1),0)],
          [m.labels.reject,rejected.length],[m.groups,new Set(rejected.map(combination)).size],[m.missed,filtered.filter(r=>state(r)==='missed').length],
          [m.stale,filtered.filter(r=>r.stale).length]].map(([label,n])=><div key={label}>{label}<b>{n}</b></div>)}
      </div>
      {y&&<section className={s.panel} aria-label={m.map}>
        <div className={s.line}><h2>{m.map}</h2>{axisSelect(0)}{axisSelect(1)}</div>
        <small>{m.note} {plot.missing>0&&<> · {plot.missing} {m.outside}</>}</small>
        <div className={s.scroll}><table className={s.grid}><thead><tr><th>{names[y]??y} ↓</th>
          {plot.columns.map(c=><th key={c}>{value(x,c)}</th>)}</tr></thead>
          <tbody>{plot.rows.map(r=><tr key={r}><th>{value(y,r)}</th>{plot.columns.map(c=>{
            const k=c+':'+r,items=plot.cells.get(k)??[],kinds=distinct(items.map(state));
            const status=items.length===0?'absent':kinds.length>1?'mixed':state(items[0]);
            const label=`${value(x,c)} × ${value(y,r)} · ${m.labels[status]} · ${items.length}`;
            return <td key={c}><button data-tone={status} title={label} aria-label={label} disabled={!items.length} aria-pressed={cell===k} onClick={()=>reset(cell===k?'':k)}>{items.length||'·'}</button></td>;
          })}</tr>)}</tbody></table></div>
        <div className={s.legend}>{Object.entries(m.labels).map(([k,v])=><span key={k}><i data-tone={k}/>{v}</span>)}</div>
      </section>}
      <div className={s.line}><h2>{m.list} · {shown.length}</h2>
        <small>{m.comparable} {comparable} / {shown.length}</small>
        {cell&&<Button onClick={()=>reset()}>{m.unselect} ×</Button>}
        <label>{m.rank}<SelectControl aria-label={m.rank} value={activeSort} onValueChange={value=>{setSort(value);setPage(0);}}
          options={ranks}/></label>
      </div>
      {record&&<ExplorationDetail key={record.id} row={record} rows={all} close={()=>select('')} refresh={query.refresh} open={open}/>}
      {!shown.length?<p role="status">{m.empty}</p>:<div className={s.scroll} key={current}><table className={s.table}>
        <thead><tr>{[m.name,m.annual,m.dd,m.win,m.payoff,m.util,m.total].map(h=><th scope="col" key={h}>{h}</th>)}
          <th scope="col">{m.window}<small>{m.cost}</small></th><th scope="col">{m.status}</th><th scope="col">{m.detail}</th></tr></thead>
        <tbody>{shown.slice(current*size,(current+1)*size).map(r=><tr key={r.id} data-selected={r.id===selected}>
          <td><b title={title(r)}>{title(r)}</b><small>{origin(r)} · {batches(r).join(' / ')||r.strategy}</small><Validation row={r}/></td>
          <td>{percent(r.metrics.annualized_return)}</td><td>{percent(r.metrics.max_drawdown)}</td><td>{percent(r.metrics.win)}</td>
          <td>{r.metrics.payoff?.toFixed(2)??'—'}</td><td>{percent(r.metrics.util)}</td><td>{percent(r.metrics.total_return)}</td>
          <td>{windowOf(r)}<small>{costOf(r)}</small></td>
          <td><span data-tone={state(r)}>{m.labels[state(r)]}</span>
            {r.stale&&<small>{m.stale} · {m.previousDecision} {m.labels[r.decision]}</small>}</td>
          <td><Button onClick={()=>open(r)}>{m.detail}</Button></td>
        </tr>)}</tbody>
      </table></div>}
      {shown.length>size&&<div className={s.line}><Button disabled={!current} onClick={()=>setPage(current-1)}>{m.prev}</Button>{current+1} / {Math.ceil(shown.length/size)}<Button disabled={(current+1)*size>=shown.length} onClick={()=>setPage(current+1)}>{m.next}</Button></div>}
      </>}
    </div>
  </AppShell>;
}
