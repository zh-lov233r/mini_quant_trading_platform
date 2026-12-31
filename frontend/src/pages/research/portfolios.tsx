import { useCallback, useRef, useState } from "react";
import AppShell from "@/components/AppShell";
import Link from "@/components/workspace/WorkspaceLink";
import { Button, buttonClassName } from "@/components/workspace/Button";
import { SelectControl } from "@/components/workspace/SelectControl";
import { useI18n } from "@/i18n/provider";
import { portfolioMessages } from "@/i18n/messages/portfolio";
import { useResearchQuery } from "@/hooks/useResearchQuery";
import { cancelPortfolio, portfolioDetail, portfolioRuns, repeatPortfolio, reviewPortfolio, submitPortfolio } from "@/api/portfolio";
import PortfolioEditor from "@/components/research/PortfolioEditor";
import PortfolioResults, { usePortfolioFilters } from "@/components/research/PortfolioResults";
import type { PortfolioPlan, PortfolioReview, PortfolioRun } from "@/types/portfolio";
import { initialPortfolio, performanceText } from "@/utils/portfolio";
import s from "@/components/research/Portfolio.module.css";

const finished = (run: PortfolioRun) => !["queued", "running"].includes(run.status);
function Setup({review, plan}: {review: PortfolioReview; plan: PortfolioPlan}) {
  const {locale} = useI18n(), m = portfolioMessages[locale];
  const estimated = plan.pool === "shared" ? 1 : plan.members.length;
  const sessions = Math.max(1,(Date.parse(plan.end)-Date.parse(plan.start))/86400000*252/365.25);
  const names = Math.max(1,...review.periods.map(p=>p.coverage.length));
  const hasSR = plan.members.some(member=>member.strategy_type==="support_resistance");
  const perTrial = (hasSR?31.2:.77)*sessions/1000*names/512;
  return <section className={s.card}>
    <div className={s.line}><h2>{m.review}</h2><span>{plan.start} – {plan.end}</span>
      <strong>{performanceText("capital",plan.capital)} USD</strong></div>
    <div className={s.scroll}><table><thead><tr>
      <th>{m.members}</th><th>{m.weighted}</th><th>{m.allocationCash}</th><th>{m.order}</th>
    </tr></thead><tbody>{review.members.map(row=><tr key={row.key}>
      <td><details><summary>{row.key} · {row.name} · v{row.algorithm_revision}</summary>
        <pre>{JSON.stringify(row.params,null,2)}</pre><code>{row.params_hash}</code></details></td>
      <td>{performanceText("exposure",row.weight)}</td><td>{performanceText("budget",row.budget)}</td><td>{row.priority}</td>
    </tr>)}</tbody></table></div>
    <p>{[m[plan.pool],m[plan.execution],m[plan.allocation],m[plan.year],m[plan.weighting],
      plan.weighting!=="drift" && m[plan.cadence],plan.weighting!=="drift" && m[plan.adjustment],
      m[plan.concentration]+" "+performanceText("exposure",plan.limit),m[plan.brake],
      plan.fee_policy==="full"?m.fullFee:m[plan.fee_policy],m[plan.persist]].filter(Boolean).join(" · ")}</p>
    <div className={s.line}>
      <span>{m.estimated} {estimated}</span>
      {["inverse","combined","risk_budget"].includes(plan.weighting)&&<span>{m.extra} +{plan.members.length}</span>}
      <span>{m.previewHint} {review.estimated_rows.toLocaleString(locale)}</span>
      {review.estimated_replays!=null&&<span>{m.replayBudget} {review.estimated_replays.toLocaleString(locale)}</span>}
      {review.estimated_replays!=null&&<small>{m.timeEstimate} {Math.max(1,Math.ceil(perTrial*review.estimated_replays/60)).toLocaleString(locale)} {m.minuteUnit}</small>}
      <span>{m.storage} {Math.ceil(review.estimated_rows*512/1048576)} MiB</span>
    </div>
    {!!review.alternatives?.length&&<details><summary>{m.parameterOptions} · {review.alternatives.length}</summary>
      {review.alternatives.map(v=><p key={v.key}>{v.parent_key} · {v.key}{v.grade&&" · "+v.grade} · {JSON.stringify(v.overrides)}</p>)}</details>}
    {review.excluded_figis.length > 0 && <p role="status">{m.exclusions} {review.excluded_figis.join(", ")}</p>}
    <details><summary>{m.details} · {m.yearCount} {review.periods.length}</summary>
      <div className={s.scroll}><table><thead><tr><th>{m.start}</th><th>{m.end}</th><th>{m.universeCount}</th><th>{m.coverage}</th></tr></thead>
        <tbody>{review.periods.map(p=><tr key={p.start}><td>{p.start}</td><td>{p.end}</td><td>{p.active.length}</td><td>{p.coverage.length}</td></tr>)}</tbody></table></div>
      <pre>{JSON.stringify(plan,null,2)}</pre>
      <small>{m.fingerprint} {review.review} · Python {review.engine} · C++ {review.binary}</small>
    </details>
  </section>;
}

export default function PortfolioPage() {
  const {locale}=useI18n(), m=portfolioMessages[locale];
  const [draft,setDraft]=useState(()=>initialPortfolio(locale));
  const filters=usePortfolioFilters();
  const [preview,setPreview]=useState<PortfolioReview|null>(null);
  const [id,select]=useState(""), [other,setOther]=useState("");
  const [cost,setCost]=useState("");
  const [candidatePage,setCandidatePage]=useState(0);
  const [busy,setBusy]=useState(false), [error,setError]=useState("");
  const lock=useRef(false), operation=useRef({payload:"",key:""});
  const list=useResearchQuery(portfolioRuns,rows=>rows.every(finished),true,{refreshOnVisible:true});
  const detail=useResearchQuery(useCallback(()=>portfolioDetail(id),[id]),finished,!!id);
  const reference=useResearchQuery(useCallback(()=>portfolioDetail(other),[other]),finished,!!other);
  const run=id===detail.data?.id ? detail.data : null;
  const compare=other===reference.data?.id ? reference.data : null;
  const feeText=(x:PortfolioRun)=>
    [x.fee_policy==="full"?m.fullFee:m[x.fee_policy],x.commission_bps+" bp","$"+x.minimum,x.slippage_bps+" bp"].join(" · ");
  const completed=(list.data??[]).filter(x=>x.id!==id&&x.status==="completed");
  const feeOptions=Array.from(new Set(completed.map(feeText)));
  const activeFee=feeOptions.includes(cost)?cost:"";
  const options=completed.filter(x=>!activeFee||feeText(x)===activeFee);
  const label=(item:PortfolioRun)=>item.name+" · "+item.created_at.slice(0,10)+" · "+item.id.slice(0,6);
  function open(value:string) {
    select(value); setError(""); setCost(""); setCandidatePage(0);
    if(other===value || !value) setOther("");
  }
  function edit(plan:PortfolioPlan) {
    setDraft(plan);setPreview(null);setError("");
  }
  async function act(action:"review"|"submit"|"cancel"|"replay", candidate?:number|"rolling") {
    if(lock.current) return;
    lock.current=true;setBusy(true);setError("");
    try {
      if(action==="review") {
        setPreview(null);
        setPreview(await reviewPortfolio(draft));
        return;
      }
      const payload=JSON.stringify([action,id,preview?.review,candidate]);
      if(operation.current.payload!==payload) operation.current={payload,key:crypto.randomUUID()};
      const key=operation.current.key;
      let next: PortfolioRun;
      if(action==="cancel") next=await cancelPortfolio(id);
      else if(action==="replay") next=await repeatPortfolio(id,key,candidate);
      else if(preview) next=await submitPortfolio(draft,preview.review,key);
      else return;
      operation.current={payload:"",key:""};
      if(action==="submit") setPreview(null);
      open(next.id);
      if(action==="cancel") await detail.refresh();
      await list.refresh();
    } catch(err) {
      setError(err instanceof Error?err.message:String(err));
    } finally {lock.current=false;setBusy(false);}
  }
  const fault=error||list.error||(id&&detail.error)||(other&&reference.error);
  return <AppShell title={m.title} contentMode="wide" actions={
    <Link className={buttonClassName()} href="/research">{m.back}</Link>}>
    <div className={s.root}>
      <div className={s.line}>
        <h1>{m.title}</h1><small>{m.safety}</small>
        <Button disabled={busy||list.loading} onClick={()=>{void list.refresh(); if(id) void detail.refresh();}}>{m.refresh}</Button>
      </div>
      <div className={s.workspace}>
        <aside className={s.rail}>
          <Button variant={id?"secondary":"primary"} disabled={busy} onClick={()=>open("")}>＋ {m.newRun}</Button>
          <div className={s.line}><strong>{m.runs}</strong><small>{m.recent}</small></div>
          {!list.data?.length&&<small>{list.loading?m.loading:m.empty}</small>}
          {list.data?.map(item=><button key={item.id} disabled={busy} aria-current={id===item.id?"page":undefined}
            className={s.run} onClick={()=>open(item.id)}><strong>{item.name}</strong>
            <small>{m[item.status]} · {item.created_at.slice(0,10)} · {item.id.slice(0,6)}</small></button>)}
        </aside>
        <div className={s.stack}>
          {fault&&<p role="alert">{fault}</p>}
          {!id ? <form className={s.stack} onSubmit={e=>{e.preventDefault();void act("review");}}>
            <fieldset className={s.stack} disabled={busy}>
              <PortfolioEditor plan={draft} change={edit}/>
              {preview&&<Setup review={preview} plan={draft}/>}
              <div className={s.line}>
                <Button variant={preview?"secondary":"primary"} type="submit">{busy?m.loading:m.review}</Button>
                {preview&&<Button variant="primary" onClick={()=>void act("submit")}>{m.submit}</Button>}
              </div>
            </fieldset>
          </form> : run ? <>
            <section className={s.card}>
              <div className={s.line}><h2>{run.name} · {m[run.status]}</h2>
                <Button disabled={busy} onClick={()=>{edit(run.spec);open("");}}>{m.clone}</Button>
                <Button disabled={busy || (!!run.spec.search && run.status==="completed")} onClick={()=>void act(finished(run)?"replay":"cancel")}>
                  {!finished(run)?m.cancel:run.status==="completed"?m.replay:m.retry}
                </Button>
              </div>
              {!finished(run)&&<progress aria-label={m[run.status]} value={run.progress} max={100}/>}
              {run.summary?.rolling&&<details open><summary>{m.walkSelection}</summary>
                <p>{m.annual} {performanceText("annual",run.summary.rolling.metrics.annual)} · {m.drawdown} {performanceText("drawdown",run.summary.rolling.metrics.drawdown)}</p>
                <table><thead><tr><th>{m.yearCount}</th><th>{m.trainingWindow}</th><th>{m.members}</th></tr></thead>
                <tbody>{run.summary.rolling.decisions.map(d=><tr key={d.year}><td>{d.year}</td>
                  <td>{d.trained_from} – {d.validated_on}</td><td>{d.keys.join(", ")} · {m[d.weighting]} · {m.cash_fraction} {performanceText("exposure",d.cash)}</td></tr>)}</tbody></table>
                <Button disabled={busy} onClick={()=>void act("replay","rolling")}>{m.replayRolling}</Button></details>}
              {run.summary?.candidates&&<details open><summary>{m.searchResults} · {run.summary.candidates.length}</summary><div className={s.scroll}><table>
                <thead><tr>{[m.members,m.weighting,m.cash_fraction,m.annual,m.drawdown,m.replay].map(label=><th key={label}>{label}</th>)}</tr></thead>
                <tbody>{run.summary.candidates.map((c,index)=>({c,index})).sort((a,b)=>
                  ((b.c.metrics.annual??-Infinity)-(b.c.metrics.drawdown??0))-((a.c.metrics.annual??-Infinity)-(a.c.metrics.drawdown??0))
                ).slice(candidatePage*25,(candidatePage+1)*25).map(({c,index})=><tr key={index}><td>{index===0&&<strong>{m.baseline}</strong>}{c.keys.join(", ")}
                  <small>{c.weights.map(w=>performanceText("exposure",w)).join(" / ")}</small></td><td>{m[c.weighting]}</td><td>{performanceText("exposure",c.cash)}</td>
                  <td>{performanceText("annual",c.metrics.annual)}</td><td>{performanceText("drawdown",c.metrics.drawdown)}</td>
                  <td>{c.error&&<span>{c.error}</span>}{c.selection_reason&&<small>{m[c.selection_reason==="unavailable"?"unavailableCandidate":c.selection_reason]}</small>}<Button disabled={busy||!c.path} onClick={()=>void act("replay",index)}>{m.replay}</Button></td></tr>)}</tbody>
                </table></div>
                {run.summary.candidates.length>25&&<div className={s.line}>
                  <Button disabled={candidatePage===0} onClick={()=>setCandidatePage(x=>x-1)}>{m.prevCandidates}</Button>
                  <span>{candidatePage+1} / {Math.ceil(run.summary.candidates.length/25)}</span>
                  <Button disabled={(candidatePage+1)*25>=run.summary.candidates.length} onClick={()=>setCandidatePage(x=>x+1)}>{m.nextCandidates}</Button>
                </div>}</details>}
              {run.error_code&&<p role="alert">{run.error_code} · {run.error_detail}</p>}
              {run.summary?.baseline_error&&<p role="alert">{m.baseline} · {run.summary.baseline_error}</p>}
              {run.source_id&&<Button variant="ghost" disabled={busy} onClick={()=>open(run.source_id??"")}>{m.source} · {run.source_id}</Button>}
              {run.summary?.matched_source!=null&&<strong>{run.summary.matched_source?m.match:m.different+" "+(run.summary.first_difference??"—")}</strong>}
              <details><summary>{m.details} · {run.spec.start} – {run.spec.end} · {m[run.persist]}</summary>
                <Setup review={run.snapshot} plan={run.spec}/><small>{m.archive} {run.inputs??"—"}</small></details>
              {run.summary&&<div className={s.line}>
                <label>{m.costFilter}
                  <SelectControl aria-label={m.costFilter} value={activeFee||"all"}
                    onValueChange={value=>{setCost(value==="all"?"":value);setOther("");}}
                    options={[{value:"all",label:m.all},...feeOptions.map(value=>({value,label:value}))]}/>
                </label>
                <label>{m.compare}
                <SelectControl aria-label={m.compare} value={other||"none"} onValueChange={v=>setOther(v==="none"?"":v)}
                  options={[{value:"none",label:m.none},...options.map(x=>({value:x.id,label:label(x)}))]}/></label>
                {compare&&<Button disabled={busy} onClick={()=>{setCost("");select(other);setOther(id);}}>{m.swap}</Button>}
                {other&&reference.loading&&<small role="status">{m.loading}</small>}
              </div>}
              {compare&&<small>{run.name} · {feeText(run)} / {compare.name} · {feeText(compare)}</small>}
            </section>
            {run.summary&&<PortfolioResults run={run} reference={compare} filters={filters}/>}
          </> : detail.loading&&<p role="status">{m.loading}</p>}
        </div>
      </div>
    </div>
  </AppShell>;
}
