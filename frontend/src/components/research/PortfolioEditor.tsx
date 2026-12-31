import { useCallback } from "react";
import { Button } from "@/components/workspace/Button";
import { SelectControl } from "@/components/workspace/SelectControl";
import { useI18n } from "@/i18n/provider";
import { portfolioMessages, type PortfolioLabels } from "@/i18n/messages/portfolio";
import { useResearchQuery } from "@/hooks/useResearchQuery";
import { getStrategyCatalog, listStrategies } from "@/api/strategies";
import type { PortfolioMember, PortfolioPlan } from "@/types/portfolio";
import { initialMember,scalarFields } from "@/utils/portfolio";
import { getStrategyTemplateCopy } from "@/utils/strategy";
import PortfolioParameterOptions from "./PortfolioParameterOptions";
import s from "./Portfolio.module.css";

type Props={plan:PortfolioPlan; change:(plan:PortfolioPlan)=>void};
export default function PortfolioEditor({plan,change}:Props) {
  const {locale}=useI18n();
  const m:PortfolioLabels=portfolioMessages[locale];
  const label=(key:keyof PortfolioLabels)=>m[key];
  const catalog=useResearchQuery(getStrategyCatalog,()=>true);
  const strategies=useResearchQuery(useCallback(()=>listStrategies({includeVersions:true}),[]),()=>true);
  const set=(updates:Partial<PortfolioPlan>)=>change({...plan,...updates});
  const patch=(member:PortfolioMember,updates:Partial<PortfolioMember>)=>set({
    members:plan.members.map(item=>item.key===member.key ? {...member,...updates}:item)
  });
  const pick=<K extends keyof PortfolioPlan & keyof PortfolioLabels>(key:K, choices:readonly (PortfolioPlan[K] & keyof PortfolioLabels)[])=>(
    <label>{m[key]}<SelectControl aria-label={m[key]} value={String(plan[key])} onValueChange={value=>{
      const option=choices.find(x=>x===value);
      if(!option) return;
      if(key==="pool" && option==="independent") set({pool:"independent",execution:"separate",allocation:"target"});
      else if(key==="distribution") set({[key]:option,members:plan.members.map(x=>({...x,
        weight:option==="custom" ? 1/plan.members.length : null}))});
      else if(key==="universe") set({[key]:option,symbols:option==="symbols"?["AAPL","MSFT"]:[]});
      else set({[key]:option});
    }} options={choices.map(value=>({value,label:key==="fee_policy" && value==="full" ? m.fullFee : label(value)}))}/></label>);
  const number=(key: keyof PortfolioPlan & keyof PortfolioLabels,scale=1)=>
    <label>{m[key]}<input type="number" min={0} step="any" value={Number((Number(plan[key])*scale).toFixed(8))}
      onChange={e=>set({[key]:Number(e.target.value)/scale})}/></label>;
  function memberEditor(a: PortfolioMember) {
    const selected=strategies.data?.find(x=>x.id===a.strategy_id);
    const template=catalog.data?.find(x=>x.strategy_type===a.strategy_type);
    const fields=scalarFields(selected?.params??template?.defaults);
    const options=(catalog.data??[]).map(x=>({value:x.strategy_type,label:getStrategyTemplateCopy(x.strategy_type,locale).label}));
    return <div key={a.key} className={s.member}>
      <div className={s.line}>
        <b>{a.key}</b><label>{m.family}<SelectControl aria-label={a.key+" "+m.family} value={a.strategy_type} options={options}
          onValueChange={value=>{
            const type=catalog.data?.find(x=>x.strategy_type===value)?.strategy_type;
            if(type) patch(a,{strategy_type:type,strategy_id:null,name:getStrategyTemplateCopy(type,locale).label,strategy_overrides:{},parameter_options:[]});
          }}/></label>
        <label>{m.strategy}<SelectControl aria-label={a.key+" "+m.strategy} value={a.strategy_id??"default"}
          options={[{value:"default",label:m.preset},...(strategies.data??[]).filter(x=>x.strategy_type===a.strategy_type&&!x.execution_unavailable_reason)
            .map(x=>({value:x.id,label:`${x.display_name??x.name} · v${x.version} · r${x.algorithm_revision} · ${x.status}`}))]}
          onValueChange={value=>patch(a,{strategy_id:value==="default"?null:value,strategy_overrides:{},parameter_options:[]})}/></label>
        <label>{m.order}<input className={s.short} type="number" min={0} value={a.priority}
          onChange={e=>patch(a,{priority:Number(e.target.value)})}/></label>
        {plan.distribution==="custom"&&<label>{m.weight}<input className={s.short} type="number" min={0} max={100} step="any"
          value={Number(((a.weight??0)*100).toFixed(8))} onChange={e=>patch(a,{weight:Number(e.target.value)/100})}/></label>}
        <Button variant="ghost" disabled={plan.members.length<=2} onClick={()=>set({members:plan.members.filter(x=>x.key!==a.key)})}>{m.delete}</Button>
      </div>
      <details open={Object.keys(a.strategy_overrides).length>0||undefined}>
        <summary>{m.override} · {Object.keys(a.strategy_overrides).length}</summary>
        <div className={s.grid}>
          <label>{m.name}<input maxLength={128} value={a.name} onChange={e=>patch(a,{name:e.target.value})}/></label>
          <label>{m.param}<SelectControl aria-label={a.key+" "+m.param} value="choose"
            options={[{value:"choose",label:m.param},...Object.keys(fields).filter(x=>!(x in a.strategy_overrides)).map(x=>({value:x,label:x}))]}
            onValueChange={key=>{if(key in fields) patch(a,{strategy_overrides:{...a.strategy_overrides,[key]:fields[key]}});}}/></label>
        </div>
        {Object.entries(a.strategy_overrides).map(([key,value])=>{
          const update=(next:number|string|boolean)=>patch(a,{strategy_overrides:{...a.strategy_overrides,[key]:next}});
          return <div className={s.line} key={key}><label>{key}
            {typeof value==="boolean"?<input type="checkbox" checked={value} onChange={e=>update(e.target.checked)}/>:
              <input type={typeof value==="number"?"number":"text"} step="any" value={value}
                onChange={e=>update(typeof value==="number"?Number(e.target.value):e.target.value)}/>}</label>
            <Button variant="ghost" onClick={()=>{const next={...a.strategy_overrides};delete next[key];patch(a,{strategy_overrides:next});}}>{m.delete}</Button>
          </div>;
        })}
      </details>
      {plan.search && a.strategy_type!=="support_resistance"&&<PortfolioParameterOptions options={a.parameter_options??[]} fields={{...fields,...a.strategy_overrides}} onChange={options=>patch(a,{parameter_options:options})}/>}
    </div>;
  }
  return <>
    <section className={s.card}>
      <div className={s.grid}>
        <label>{m.name}<input required maxLength={128} value={plan.name} onChange={e=>set({name:e.target.value})}/></label>
        {(["start","end"] as const).map(key=><label key={key}>{m[key]}<input type="date" value={plan[key]} required
          onChange={e=>set({[key]:e.target.value})}/></label>)}
        {number("capital")}{pick("universe",["annual_liquid","symbols"])}
        {plan.universe==="annual_liquid"?number("top"):
          <label>{m.symbols}<input required defaultValue={plan.symbols.join(", ")}
            onChange={e=>set({symbols:e.target.value.toUpperCase().split(/[\s,，]+/).filter(Boolean)})}/></label>}
        {pick("year",["remove","retain","reset"])}
      </div>
      {plan.universe==="annual_liquid"&&<small>{m.liquidHint}</small>}
    </section>
    <section className={s.card}>
      <div className={s.line}><h2>{m.members} · {plan.members.length}</h2>
        {pick("distribution",["class","member","custom"])}
        <Button disabled={plan.members.length>=32} onClick={()=>{
          const idx=1+Math.max(...plan.members.map(x=>x.priority),plan.members.length);
          const type=catalog.data?.find(x=>!plan.members.some(a=>a.strategy_type===x.strategy_type))?.strategy_type??"rounded_bottom";
          const member=initialMember(type,idx,locale);
          let j=idx;
          while(plan.members.some(x=>x.key===member.key)) member.key="M"+(++j);
          const members=[...plan.members,member];
          set({members:plan.distribution==="custom"?members.map(x=>({...x,weight:1/members.length})):members});
        }}>＋ {m.add}</Button>
      </div>
      {(catalog.error||strategies.error)&&<p role="alert">{catalog.error||strategies.error}</p>}
      {catalog.loading?<p role="status">{m.loading}</p>:plan.members.map(memberEditor)}
      <small>{m.priorityHint}</small>
    </section>
    <section className={s.card}>
      <h2>{m.account}</h2>
      <div className={s.grid}>
        {pick("pool",["shared","independent"])}
        {plan.pool==="shared"&&<>{pick("execution",["separate","net"])}{pick("allocation",["target","proportional","priority"])}</>}
        {number("cash_fraction",100)}
        {pick("weighting",["drift","equal","inverse","market","combined","risk_budget"])}
        {plan.weighting!=="drift"&&<>{pick("cadence",["monthly","quarterly"])}{pick("adjustment",["natural","active"])}</>}
      </div>
    </section>
    <section className={s.card}>
      <h2>{m.risk}</h2>
      <div className={s.grid}>
        {pick("concentration",["monitor","block","trim"])}{number("limit",100)}
        {number("exposure",100)}{number("names")}{pick("brake",["none","pause","reduce"])}
        {plan.brake!=="none"&&number("threshold",100)}
        {number("commission_bps")}{number("minimum")}{number("slippage_bps")}
        {pick("fee_policy",["capped","full","reserve"])}{pick("persist",plan.search?["summary"]:["summary","full"])}
        <label><input type="checkbox" checked={!!plan.search} onChange={e=>set({search:e.target.checked,persist:"summary",members:plan.members.map(m=>({...m,parameter_options:e.target.checked?m.parameter_options:[]}))})}/>{m.search}</label>
        {plan.search&&<small>{m.searchHint} · {2**plan.members.length-plan.members.length-1}</small>}
      </div>
    </section>
  </>;
}
