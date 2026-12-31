import { useCallback, useMemo, useState } from "react";
import { portfolioCurve, portfolioRows } from "@/api/portfolio";
import { Button } from "@/components/workspace/Button";
import { SelectControl } from "@/components/workspace/SelectControl";
import { useResearchQuery } from "@/hooks/useResearchQuery";
import { portfolioMessages, type PortfolioLabels } from "@/i18n/messages/portfolio";
import { useI18n } from "@/i18n/provider";
import type { PortfolioDetail, PortfolioSection, Statistics, LedgerRecord } from "@/types/portfolio";
import { contributions, curvePoints, firstFillDifference, memberCurve, rollingComparisons, performanceText as fmt } from "@/utils/portfolio";
import s from "./Portfolio.module.css";

type Metric = keyof PortfolioLabels;
type Props = {run:PortfolioDetail; reference:PortfolioDetail|null};
const sections:PortfolioSection[]=["daily","fills","signals","positions","allocations","rejections"];
const fields:Record<PortfolioSection,Metric[]>={
  daily:["date","equity","cash","debt","gross","count","dd","fees","paid","incurred","repaid","slippage","reserved","crossed","overlap","breach"],
  fills:["date","signal_day","member","symbol","instrument","qty","before","after","mark","average","internal","notional","flow","fee","nominal","waived","paid","incurred","repaid","outstanding","deferred","slippage","reason","external_id"],
  signals:["date","member","instrument","buy","eligible","score","stage","reason"],
  positions:["date","member","symbol","instrument","quantity","average","mark","stage"],
  allocations:["date","member","weighted","invested","requested","assigned","used","cash","transfers","contribution","fees","slippage"],
  rejections:["date","member","instrument","amount","reason"],
};
const metrics:Metric[]=["total","annual","drawdown","sharpe","calmar","worst_20","worst_63","tail05","positive_252",
  "underwater","unrecovered","win_rate","cycle_win_rate","closed","profit_factor","fees","waived","paid","incurred","repaid","peak_debt",
  "slippage","turnover","avgExposure","max_weight","breach_days","overlap_days","crossed","funding"];
function Summary({run,reference}:Props) {
  const {locale}=useI18n(),m=portfolioMessages[locale];
  const summary=run.summary, other=reference?.summary;
  if(!summary) return null;
  const years=summary.years, regimes=summary.regimes;
  const table=(heading:string, rows:[string,Statistics][], cols:(Metric|"spy"|"spy_mean")[])=>(
    <div className={s.scroll}><table><thead><tr><th>{heading}</th>
      {cols.map(k=><th key={k}>{k==="spy"||k==="spy_mean"?"SPY":m[k]}</th>)}</tr></thead>
      <tbody>{rows.map(([label,row])=><tr key={label}><td>{label}</td>
        {cols.map(k=><td key={k}>{fmt(k,row[k])}</td>)}</tr>)}</tbody>
    </table>{!rows.length&&<small>{m.empty}</small>}</div>
  );
  const columns:Metric[]=["pnl","requested","assigned","used","fees","slippage","closed","win_rate"];
  return <>
    <section className={s.card}>
      <div className={s.line}><h2>{m.metrics}</h2><small>{run.spec.start} – {run.spec.end}</small></div>
      {run.spec.year==="reset"&&<small>{m.linked}</small>}
      {summary.metrics.depleted_on!=null&&<p role="alert">{m.depleted} · {String(summary.metrics.depleted_on)}</p>}
      <div className={s.scroll}><table><thead><tr><th>{m.metrics}</th><th>{run.name}</th>
        {other&&<><th>{reference?.name}</th><th>{m.change}</th></>}<th>SPY</th></tr></thead>
        <tbody>{metrics.map(label=>{
          const key=label==="avgExposure"?"exposure":label;
          const a=summary.metrics[key], b=other?.metrics[key];
          const delta=typeof a==="number"&&typeof b==="number"?a-b:null;
          return <tr key={key}><th>{m[label]}</th><td>{fmt(key,a)}</td>
            {other&&<><td>{fmt(key,b)}</td><td>{fmt(key,delta)}</td></>}<td>{fmt(key,summary.spy[key])}</td></tr>;
        })}</tbody>
      </table></div>
      <details><summary>{m.events}</summary><pre>{JSON.stringify(summary.counts,null,2)}</pre></details>
    </section>
    <section className={s.card}>
      <h2>{m.members}</h2><small>{m.requestedHint}</small>
      {table(m.family,contributions(run,true),columns)}
      {table(m.members,contributions(run,false),columns)}
      {summary.risk_attribution && <details><summary>{m.memberRisk}</summary>
        <p>{m.memberRiskHint} · {summary.risk_attribution.observations} {m.days}</p>
        <div className={s.scroll}><table><thead><tr><th>{m.member}</th><th>{m.varianceShare}</th>
          {summary.risk_attribution.keys.map(k=><th key={k}>{k}</th>)}</tr></thead>
          <tbody>{summary.risk_attribution.keys.map((k,i)=><tr key={k}><th>{k}</th>
            <td>{fmt("exposure",summary.risk_attribution?.share[i])}</td>
            {summary.risk_attribution?.keys.map((col,j)=><td key={col}>{fmt("correlation",summary.risk_attribution?.correlation[i]?.[j])}</td>)}
          </tr>)}</tbody></table></div></details>}
    </section>
    <section className={s.card}>
      <h2>{m.years}</h2>{table(m.years,Object.entries(years),["total","spy","drawdown","sharpe","worst_20","tail05"])}
      <h2>{m.regime}</h2>
      {table(m.regime,(["up","range","down","high","normal"] as const).filter(k=>k in regimes).map(k=>[m[k],regimes[k]]),
        ["days","episodes","mean","spy_mean","worst","positive_segments","largest_segment"])}
    </section>
  </>;
}

function Windows({rows,other,baseline,inspect,ready}:{
  rows:LedgerRecord[]; other:LedgerRecord[]; baseline:string; inspect:(day:string)=>void; ready:boolean;
}) {
  const {locale}=useI18n(),m=portfolioMessages[locale];
  const [length,setLength]=useState("63"),[regime,setRegime]=useState("all"),[year,setYear]=useState("all");
  const years=Array.from(new Set(rows.map(r=>r.date.slice(0,4))));
  const result=useMemo(()=>ready?rollingComparisons(rows,other,Number(length),regime,year==="all"?"":year):null,
    [rows,other,length,regime,year,ready]);
  return <div className={s.stack}>
    <h2>{m.windowTitle}</h2>
    <div className={s.grid}>
      <label>{m.windowLength}<SelectControl aria-label={m.windowLength} value={length} onValueChange={setLength}
        options={["1","20","63","252"].map(value=>({value,label:value+" · "+m.days}))}/></label>
      <label>{m.startMarket}<SelectControl aria-label={m.startMarket} value={regime} onValueChange={setRegime}
        options={(["all","up","range","down","high","normal"] as const).map(value=>({value,label:m[value]}))}/></label>
      <label>{m.endYear}<SelectControl aria-label={m.endYear} value={year} onValueChange={setYear}
        options={[{value:"all",label:m.all},...years.map(value=>({value,label:value}))]}/></label>
    </div>
    <small>{m.rollingHint}</small>
    {!ready ? null : !result ? <p>{m.empty}</p> : <>
      <div className={s.line}>
        <strong>{m.avgReturn} · {fmt("total",result.mean)}</strong>
        {result.comparison!=null&&<span>{baseline} · {fmt("total",result.comparison)}</span>}
        <span>SPY · {fmt("total",result.spy)}</span>
        <span>{m.aheadOf} {baseline} · {result.ahead}/{result.n}</span>
      </div>
      <div className={s.line}>
        <span>{m.weakest} · {result.worst.start} – {result.worst.end} · {fmt("total",result.worst.value)}</span>
        <Button onClick={()=>inspect(result.worst.end)}>{m.inspect}</Button>
      </div>
    </>}
  </div>;
}

function Growth({run,reference,date,change,inspectFills}:Props&{
  date:string;change:(date:string)=>void;inspectFills:(date:string)=>void;
}) {
  const {locale}=useI18n(),m=portfolioMessages[locale];
  const a=useResearchQuery(useCallback(()=>portfolioCurve(run.id),[run.id]),()=>true);
  const id=reference?.id;
  const b=useResearchQuery(useCallback(()=>id?portfolioCurve(id):Promise.resolve([]),[id]),()=>true,!!id);
  const [track,setTrack]=useState("");
  const groups=useMemo(()=>{
    const families=new Map<string,number[]>();
    const members=run.snapshot.members.map((member,i)=>{
      const indices=families.get(member.strategy_type)??[];
      indices.push(i);
      families.set(member.strategy_type,indices);
      return {value:"m/"+member.key,label:member.key+" · "+member.name,indices:[i]};
    });
    return [...Array.from(families,([key,indices])=>({value:"f/"+key,label:m.family+" · "+key,indices})),...members];
  },[run.snapshot.members,m.family]);
  const active=groups.find(g=>g.value===track);
  const points=useMemo(()=>{
    const rows=curvePoints(a.data??[],id?(b.data??[]):[]);
    const contribution=active?memberCurve(a.data??[],active.indices,run.spec.year==="reset"):null;
    const start=rows.length?contribution?.get(rows[0].date):null;
    return rows.map(p=>{
      const value=contribution?.get(p.date);
      return {...p,contribution:start!=null&&start>0&&value!=null?value/start:null};
    });
  },[a.data,b.data,id,active,run.spec.year]);
  const index=points.findIndex(p=>p.date===date);
  const current=index<0?points.length-1:index;
  const point=points[current];
  const every=points.flatMap(p=>[p.equity,p.spy,p.other??1,p.contribution??1]);
  const low=Math.min(1,...every), high=Math.max(1,...every);
  const x=(i:number)=>Math.round(1000*i/Math.max(1,points.length-1));
  const y=(n:number)=>Math.round(220-(n-low)/Math.max(.01,high-low)*210);
  const lines=[["equity",run.name,"var(--accent)"],["spy","SPY","var(--muted)"],["other",reference?.name,"#bb8026"],
    ["contribution",point?.contribution!=null?active?.label:null,"#8e65d1"]] as const;
  const fault=a.error||(id&&b.error);
  const difference=useMemo(()=>id&&a.data&&b.data?firstFillDifference(a.data,b.data):null,[id,a.data,b.data]);
  const snapshot=a.data?.find(row=>row.date===point?.date);
  const target=snapshot?.weights,invested=snapshot?.invested;
  const weights=active&&Array.isArray(target)&&Array.isArray(invested)&&Number(snapshot?.equity)>0 ? {
    goal:active.indices.reduce((v,i)=>v+target[i],0),
    actual:active.indices.reduce((v,i)=>v+invested[i],0)/Number(snapshot?.equity),
  }:null;
  return <section className={s.card}>
    <div className={s.line}><h2>{m.curve}</h2><strong>{point?.date}</strong></div>
    <div className={s.line}>
      <label>{m.sleeveCurve}
        <SelectControl aria-label={m.sleeveCurve} value={active?.value??"none"} onValueChange={setTrack}
          options={[{value:"none",label:m.none},...groups]}/>
      </label>
      {active&&<small>{m.sleeveHint}</small>}
      {active&&point&&point.contribution==null&&<small>{m.pairedOnly}</small>}
    </div>
    {reference&&(reference.spec.start!==run.spec.start||reference.spec.end!==run.spec.end)&&<p>{m.warning}</p>}
    {fault?<p role="alert">{fault}</p>:a.loading||(id&&b.loading)?<p role="status">{m.loading}</p>:!point?<p>{m.noCommon}</p>:<>
      <div className={s.line}>{lines.map(([key,name,color])=>name&&<span key={key} style={{color}}>
        {name} · {point[key]?.toFixed(4)}
      </span>)}</div>
      <svg className={s.chart} role="img" aria-label={m.curve} viewBox="0 0 1000 230" preserveAspectRatio="none">
        <line x1={0} x2={1000} y1={y(1)} y2={y(1)} stroke="var(--line)"/>
        {lines.map(([key,name,color])=>name&&<polyline key={key} points={points.map((p,i)=>x(i)+","+y(p[key]??1)).join(" ")}
          fill="none" stroke={color} strokeWidth={key==="equity"?2.5:1.5} vectorEffect="non-scaling-stroke"/>)}
        <line x1={x(current)} x2={x(current)} y1="0" y2="230" stroke="var(--ink)" strokeDasharray="4 4"/>
      </svg>
      <input type="range" min={0} max={points.length-1} value={current} aria-label={m.chartHint}
        aria-valuetext={point.date} onChange={event=>change(points[Number(event.target.value)].date)}/>
      <div className={s.line}><small>{points[0].date} – {points[points.length-1].date}</small>
        <small>{m.chartHint}</small><Button onClick={()=>change(point.date)}>{m.inspect}</Button></div>
      {weights&&<div className={s.line}>
        <span>{m.weighted} · {fmt("exposure",weights.goal)}</span>
        <span>{m.actualWeight} · {fmt("exposure",weights.actual)}</span>
        <span>{m.weightGap} · {fmt("exposure",weights.actual-weights.goal)}</span>
      </div>}
      {difference===""&&<small>{m.sameTrades}</small>}
      {difference&&<div><Button onClick={()=>inspectFills(difference)}>{m.firstTradeChange} · {difference}</Button></div>}
    </>}
    {a.data&&<Windows key={run.id} rows={a.data} other={id?b.data??[]:[]}
      ready={!fault&&!a.loading&&(!id||!b.loading)&&!!point}
      baseline={reference?.name??"SPY"} inspect={change}/>}
  </section>;
}

function Ledger({run,section,date,member,instrument,select}:{
  run:PortfolioDetail;section:PortfolioSection;date:string;member:string;instrument:string;
  select:(day:string,instrument:string)=>void;
}) {
  const {locale}=useI18n(),m=portfolioMessages[locale];
  const [offset,page]=useState(0);
  const limit=50;
  const saved=run.summary?.rows[section]!=null;
  const query=useResearchQuery(useCallback(()=>portfolioRows(run.id,section,{
    member:section==="daily"?"":member,day:date,
    instrument:["daily","allocations"].includes(section)?"":instrument,offset:String(offset),limit:String(limit),
  }),[date,instrument,member,offset,run.id,section]),()=>true,saved);
  const total=query.data?.total??0;
  function cell(row:LedgerRecord,key:Metric) {
    if(key==="weighted") return fmt("exposure",Number(row.target));
    const value=row[key];
    if(key==="date") return <Button variant="ghost" onClick={()=>select(row.date,String(row.instrument??instrument))}>{row.date}</Button>;
    if(key==="buy") return value?m.buy:m.sell;
    if(key==="signal_day") return typeof value==="number" && value>0 ?
      new Date((value-719163)*86400000).toISOString().slice(0,10) : "—";
    if(typeof value==="boolean") return value?"✓":"–";
    if(typeof value==="number") {
      if(key==="instrument") return String(value);
      if(key==="dd") return fmt("drawdown",value);
      return value.toLocaleString(locale,{maximumFractionDigits:6});
    }
    return value??"—";
  }
  const cols=fields[section];
  return <div className={s.stack}>
    <strong>{run.name} · {run.id.slice(0,6)}</strong>
    {!saved?<p>{m.unsaved}</p>:query.error?<p role="alert">{query.error}</p>:query.loading?<p role="status">{m.loading}</p>:
      !total?<p>{section==="fills"&&!date&&!member&&!instrument?m.emptyFills:m.empty}</p>:<>
        <div className={s.scroll}><table><thead><tr>
          {cols.map(key=><th key={key}>{key==="buy"?m.side:key==="member"?m.memberIdLabel:m[key]}</th>)}<th>{m.detail}</th>
        </tr></thead><tbody>{query.data?.items.map((row,i)=><tr key={offset+i}>
          {cols.map(key=><td key={key}>{cell(row,key)}</td>)}<td><details>
            <summary>{m.detail}</summary><pre>{JSON.stringify(row,null,2)}</pre>
          </details></td>
        </tr>)}</tbody></table></div>
        <div className={s.line}><small>{offset+1}–{Math.min(offset+limit,total)} / {total}</small>
          <Button disabled={!offset} onClick={()=>page(offset-limit)}>{m.prev}</Button>
          <Button disabled={offset+limit>=total} onClick={()=>page(offset+limit)}>{m.next}</Button>
        </div>
      </>}
  </div>;
}

export function usePortfolioFilters() {
  const [section,choose]=useState<PortfolioSection>("daily");
  const [date,setDate]=useState(""),[member,setMember]=useState(""),[instrument,setInstrument]=useState("");
  const [pinned,setPinned]=useState(false);
  return {section,choose,date,setDate,member,setMember,instrument,setInstrument,pinned,setPinned};
}

export default function PortfolioResults({run,reference,filters}:Props & {filters: ReturnType<typeof usePortfolioFilters>}) {
  const {locale}=useI18n(),m=portfolioMessages[locale];
  const {section,choose,date,setDate,member,setMember,instrument,setInstrument,pinned,setPinned}=filters;
  const accounts=reference?[run,reference]:[run];
  const map=new Map(accounts.flatMap(x=>x.snapshot.members).map(x=>[x.key,x.name]));
  const inspect=(day:string,asset:string)=>{setDate(day);setInstrument(asset);};
  const effectiveMember=map.has(member)?member:"";
  return <>
    <Growth run={run} reference={reference} date={date} change={setDate}
      inspectFills={day=>{inspect(day,"");setMember("");choose("fills");setPinned(true);}}/>
    <section className={s.card}>
      <div className={s.line}>
        <h2>{m.audit}</h2>
        <Button onClick={()=>{inspect("","");setMember("");setPinned(false);}}>{m.clear}</Button>
      </div>
      <div className={s.line}>
        {sections.map(k=><Button key={k} variant={section===k?"primary":"secondary"} aria-pressed={section===k}
          onClick={()=>choose(k)}>{m[k]}</Button>)}
      </div>
      <div className={s.grid}>
        <label>{m.date}<input type="date" value={date} onChange={e=>setDate(e.target.value)}/></label>
        {section!=="daily"&&<label>{m.memberIdLabel}
          <SelectControl aria-label={m.memberIdLabel} value={effectiveMember||"*"} onValueChange={v=>setMember(v==="*"?"":v)}
            options={[{value:"*",label:m.all},...Array.from(map,([value,name])=>({value,label:value+" · "+name}))]}/>
        </label>}
        {!["daily","allocations"].includes(section)&&<label>{m.instrument}<input type="number" value={instrument} min="1"
          onChange={e=>setInstrument(e.target.value)}/></label>}
      </div>
      {reference&&<label><input type="checkbox" checked={pinned} onChange={e=>setPinned(e.target.checked)}/>{m.compare} · {reference.name}</label>}
      {(pinned?accounts:[run]).map(item=><Ledger key={[item.id,section,date,effectiveMember,instrument].join("/")}
        run={item} section={section} date={date} member={effectiveMember} instrument={instrument} select={inspect}/>)}
    </section>
    <Summary run={run} reference={reference}/>
  </>;
}
