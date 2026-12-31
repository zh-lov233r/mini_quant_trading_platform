import { Button } from "@/components/workspace/Button";
import { SelectControl } from "@/components/workspace/SelectControl";
import { useI18n } from "@/i18n/provider";
import { portfolioMessages } from "@/i18n/messages/portfolio";
import type { PortfolioMember } from "@/types/portfolio";
import s from "./Portfolio.module.css";

type Values=PortfolioMember["strategy_overrides"];
type Props={options:Values[];fields:Values;onChange:(options:Values[])=>void};
export default function PortfolioParameterOptions({options,fields,onChange}:Props) {
  const {locale}=useI18n(), m=portfolioMessages[locale];
  function update(index:number,option:Values) {
    onChange(options.map((prior,i)=>i===index?option:prior));
  }
  return <details open={options.length>0||undefined}><summary>{m.parameterOptions} · {options.length}</summary>
    {options.map((option,i)=><fieldset key={i} className={s.grid}><legend>{m.parameterOptions} {i+1}</legend>
      {Object.entries(option).map(([key,value])=><label key={key}>{key}
        {typeof value==="boolean"?<input type="checkbox" checked={value} onChange={e=>update(i,{...option,[key]:e.target.checked})}/>:
          <input value={value} type={typeof value==="number"?"number":"text"} step="any"
            onChange={e=>update(i,{...option,[key]:typeof value==="number"?Number(e.target.value):e.target.value})}/>}</label>)}
      <SelectControl aria-label={m.param} value="" options={[{value:"",label:m.param},...Object.keys(fields)
        .filter(k=>!(k in option)).map(k=>({value:k,label:k}))]} onValueChange={k=>{if(k in fields)update(i,{...option,[k]:fields[k]});}}/>
      <Button variant="ghost" onClick={()=>onChange(options.filter((_,j)=>i!==j))}>{m.delete}</Button>
    </fieldset>)}
    <Button disabled={options.length>=4||typeof fields["risk.position_size_pct"]!=="number"}
      onClick={()=>onChange([...options,{"risk.position_size_pct":Number((Number(fields["risk.position_size_pct"])*(.8-.1*options.length)).toFixed(6))}])}>
      {m.addOption}</Button></details>;
}
