import type { PortfolioDetail, PortfolioMember, PortfolioPlan, Statistics, LedgerRecord } from "@/types/portfolio";
import type { StrategyType } from "@/types/strategy";
import { getStrategyTemplateCopy } from "./strategy";

export function initialMember(type: StrategyType, index: number, locale: string): PortfolioMember {
  return { key: "M"+String(index).padStart(2,"0"), name: getStrategyTemplateCopy(type,locale).label,
    strategy_type: type, strategy_id: null, weight: null, priority: index, strategy_overrides: {} };
}
export function initialPortfolio(locale: string): PortfolioPlan {
  return {
    name: locale==="zh-CN" ? "趋势与岛形 · 各半" : "Trend and island · 50/50",
    start: "2020-01-01", end: "2025-12-31", universe: "annual_liquid", symbols: [], top: 512,
    members: [initialMember("trend",1,locale),initialMember("island_reversal",2,locale)],
    capital: 100000, distribution: "class", cash_fraction: 0, pool: "shared", execution: "separate",
    allocation: "target", year: "remove", weighting: "drift", cadence: "monthly", adjustment: "natural",
    concentration: "monitor", limit: .1, exposure: 1, names: 0, brake: "none", threshold: .12,
    commission_bps: 1, minimum: 1, slippage_bps: 2, fee_policy: "capped", persist: "summary",
  };
}
type Scalar = number | string | boolean;
export function scalarFields(params: unknown): Record<string, Scalar> {
  const available: Record<string,Scalar> = {};
  function visit(data: unknown, prefix: string) {
    if (!data || typeof data!=="object" || Array.isArray(data)) return;
    for(const [key, value] of Object.entries(data)) {
      if(!prefix && key!=="risk" && key!=="signal") continue;
      const path = prefix ? prefix+"."+key : key;
      if(typeof value==="string" || typeof value==="number" || typeof value==="boolean") available[path]=value;
      else visit(value,path);
    }
  }
  visit(params,"");
  return available;
}
export function performanceText(key:string,value:number|string|boolean|null|undefined) {
  if(typeof value!=="number" || !Number.isFinite(value)) return "—";
  if(["annual","total","drawdown","win_rate","cycle_win_rate","positive_252","exposure","max_weight","funding","tail05","worst_20","worst_63","mean","spy","spy_mean","worst","largest_segment","worst_day"].includes(key)) return (value*100).toFixed(2)+"%";
  return value.toLocaleString("en-US",{maximumFractionDigits:2});
}

export function contributions(run:PortfolioDetail, byFamily:boolean) {
  const groups=new Map<string,Statistics>();
  for(const row of run.summary?.members ?? []) {
    const member=run.snapshot.members.find(m=>m.key===row.member);
    if(!member) continue;
    const key=byFamily ? member.strategy_type : member.key+" · "+member.name;
    const total=groups.get(key) ?? {};
    for(const col of ["requested","assigned","used","fees","slippage","pnl","closed","wins"] as const)
      total[col]=(total[col]??0)+row[col];
    total.win_rate=total.closed?(total.wins??0)/total.closed:null;
    groups.set(key,total);
  }
  return [...groups];
}

export function memberCurve(rows: LedgerRecord[], indices:number[], reset:boolean) {
  const values = new Map<string,number>();
  let lastYear = "", basis = 0, previous = 0, linked = 1;
  for (const day of rows) {
    if (!Array.isArray(day.member)) return new Map<string,number>();
    const accounts = day.member;
    const value = indices.reduce((n,index)=>n+accounts[index],0);
    const year = day.date.slice(0,4);
    if (!lastYear || (reset && year!==lastYear)) {
      if (lastYear) linked *= previous/basis;
      basis=value;
    }
    if (!(basis>0) || !Number.isFinite(value)) return new Map<string,number>();
    values.set(day.date,linked*value/basis);
    previous=value;
    lastYear=year;
  }
  return values;
}

export function curvePoints(rows: LedgerRecord[], other: LedgerRecord[]) {
  const match=new Map(other.map(row=>[row.day,Number(row.linked)]));
  const shared=other.length ? rows.filter(row=>match.has(row.day)) : rows;
  if(!shared.length || Number(shared[0].linked)<=0 || (other.length && Number(match.get(shared[0].day))<=0)) return [];
  const first=shared[0], ref=match.get(first.day);
  return shared.map(row=>({ date:row.date, equity:Number(row.linked)/Number(first.linked),
    spy:Number(row.spy)/Number(first.spy), other:ref ? Number(match.get(row.day))/ref : null }));
}

export function firstFillDifference(rows: LedgerRecord[], other: LedgerRecord[]) {
  const reference = new Map(other.map(row => [row.day, row.fills_hash]));
  let found = false;
  for (const row of rows) {
    if (!reference.has(row.day)) continue;
    const hash = reference.get(row.day);
    if (typeof hash !== "string" || typeof row.fills_hash !== "string") return null;
    if (row.fills_hash !== hash) return row.date;
    found = true;
  }
  return found ? "" : null;
}

function regimeAtStart(rows: LedgerRecord[], i: number, filter: string) {
  if (filter === "all") return true;
  if (i < 63) return false;
  const trend = Number(rows[i].spy) / Number(rows[i-63].spy) - 1;
  if (filter !== "high" && filter !== "normal") {
    return filter === (trend > .05 ? "up" : trend < -.05 ? "down" : "range");
  }
  const daily = [];
  for (let j=i-19; j<=i; j++) daily.push(Number(rows[j].spy) / Number(rows[j-1].spy) - 1);
  const mean = daily.reduce((a,b) => a+b,0) / 20;
  const volatility = Math.sqrt(daily.reduce((n,r) => n+(r-mean)**2,0) * 252 / 20);
  return filter === (volatility >= .25 ? "high" : "normal");
}

/** The regime is known at the initial close. Only subsequent returns belong to the window. */
export function rollingComparisons(rows: LedgerRecord[], other: LedgerRecord[], length: number, regime: string, year: string) {
  const ref = new Map(other.map((r,i) => [r.day,i]));
  const windows = [];
  let aligned = 0;
  for (let end=0; end<rows.length; end++) {
    const right = rows[end], j = ref.get(right.day);
    if (other.length) {
      aligned = j == null ? 0 : aligned && ref.get(rows[end-1].day) === j-1 ? aligned+1 : 1;
      if (aligned <= length) continue;
    }
    const start = end - length;
    if (start<0 || (year && !right.date.startsWith(year)) || !regimeAtStart(rows,start,regime)) continue;
    const left = rows[start];
    if (Number(left.linked)<=0 || (j!=null && Number(other[j-length].linked)<=0)) continue;
    windows.push({start:left.date, end:right.date, value:Number(right.linked)/Number(left.linked)-1,
      spy:Number(right.spy)/Number(left.spy)-1,
      comparison:j==null ? null : Number(other[j].linked)/Number(other[j-length].linked)-1});
  }
  if (!windows.length) return null;
  const n = windows.length;
  const average = (values:number[]) => values.reduce((a,b)=>a+b,0) / n;
  return {
    n, mean:average(windows.map(w=>w.value)), spy:average(windows.map(w=>w.spy)),
    comparison:other.length ? average(windows.map(w=>w.comparison??w.spy)) : null,
    ahead:windows.filter(w=>w.value>(w.comparison??w.spy)).length,
    worst:windows.reduce((a,b)=>a.value<=b.value?a:b),
  };
}
