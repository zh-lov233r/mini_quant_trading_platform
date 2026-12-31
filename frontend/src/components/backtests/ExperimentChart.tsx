import {useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {getBacktestEquity} from '@/api/backtests';
import {usePreference} from '@/components/workspace/preferences';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import type {CatalogItem} from '@/types/backtest';
import {useBench} from './BacktestDirectory';
import {conditions,returns,trialColor,trialLabel,type CurveAxis} from './catalog';
import s from './Workbench.module.css';

const HEIGHT=224, TOP=14, BASE=192;
const amount=(v:number)=>v.toFixed(2)+'%';

export default function ExperimentChart({items,storageKey,remove}:{
  items:CatalogItem[];storageKey:string;remove:(id:string)=>void;
}){
  const m=useBench(),zh=useI18n().locale==='zh-CN';
  const [axis,setAxis]=usePreference<CurveAxis>(storageKey+'.axis','session',a=>a==='session'||a==='calendar');
  const [width,setWidth]=useState(700);
  const [hover,setHover]=useState<{x:number;y:number}|null>(null);
  const frame=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const observer=new ResizeObserver(([{contentRect}])=>{if(contentRect.width)setWidth(contentRect.width);});
    observer.observe(frame.current!);
    return ()=>observer.disconnect();
  },[]);

  // Ordering and experiment polls must not reload the same immutable equity series.
  const ids=Array.from(new Set(items.flatMap(r=>r.run_id&&r.status==='completed'?[r.run_id]:[]))).sort().join(',');
  const q=useResearchQuery(useCallback(async()=>{
    const result=new Map<string,Awaited<ReturnType<typeof getBacktestEquity>>|null>();
    const runs=ids.split(',').filter(Boolean);
    for(let index=0;index<runs.length;index+=5){
      await Promise.all(runs.slice(index,index+5).map(async run=>{
        try{result.set(run,await getBacktestEquity(run,500));}
        catch{result.set(run,null);}
      }));
    }
    return result;
  },[ids]),()=>true);
  const chart=useMemo(()=>{
    const dates=new Set<number>();
    let high=0,low=0;
    const curves=items.map(r=>{
      const raw=r.run_id?q.data?.get(r.run_id):undefined;
      const points=returns(raw??[],r.initial_cash,axis);
      for(const p of points){dates.add(p.x);high=Math.max(high,p.y);low=Math.min(low,p.y);}
      return {row:r,color:trialColor(r.trial_id!),points,failed:raw===null};
    });
    return {dates:[...dates].sort((a,b)=>a-b),curves,high,low};
  },[axis,items,q.data]);
  const {dates,curves,high,low}=chart;
  const start=dates[0],end=dates[dates.length-1];
  const ticks=width<490?2:4;
  const span=high-low||1;
  const left=Math.min(width*.38,Math.max(55,Math.max(high.toFixed(1).length,low.toFixed(1).length)*8+18));
  const right=width-10;
  const x=(n:number)=>left+(right-left)*(n-start)/(end-start||1);
  const y=(n:number)=>TOP+(BASE-TOP)*(high-n)/span;
  const label=(n:number)=>axis==='session'?m.day+' '+n:new Date(n).toISOString().slice(0,10);
  const cursor=hover&&dates.length?dates.reduce((a,b)=>Math.abs(x(b)-hover.x)<Math.abs(x(a)-hover.x)?b:a):undefined;
  const observed=curves.map(c=>c.points.find(p=>p.x===cursor));
  const markers=observed.flatMap(p=>p?[p]:[]);
  const target=hover&&markers.length?markers.reduce((a,b)=>Math.abs(y(b.y)-hover.y)<Math.abs(y(a.y)-hover.y)?b:a):null;
  return <div ref={frame} className={s.chart}>
    <div className={s.axis} role="group" aria-label={m.axis}>
      {(['session','calendar'] as const).map(a=><button type="button" key={a} aria-pressed={axis===a}
        onClick={()=>{setHover(null);setAxis(a);}}>{m[a]}</button>)}
      <span>{m.selection} · {items.length}</span>
    </div>
    {!items.length?<p className={s.note}>{m.pick}</p>:!q.data?<p className={s.note}>{m.loading}</p>:<>
      <div className={s.legend}>{curves.map(({row:r,color,points,failed},i)=>{
        const point=cursor==null?points.at(-1):observed[i];
        const title=trialLabel(r,zh);
        return <div key={r.trial_id}>
          <div className={s.line}><i style={{background:color}}/><b>{title}</b>
            <button type="button" aria-label={m.removeCurve+' '+title} onClick={()=>remove(r.trial_id!)}>×</button>
          </div>
          <small>{r.window_start} – {r.window_end} · {conditions(r,zh)}</small>
          {failed?<button onClick={q.refresh}>{m.failed} · {m.retry}</button>:points.length?
            <strong>{point?point.date+'　'+amount(point.y):'—'}</strong>:<small>{m.missing}</small>}
        </div>;
      })}</div>
      {dates.length>0&&<>
        <div className={s.readout}>{cursor==null?m.curveHint:label(cursor)}</div>
        <svg className={s.plot} width="100%" height={HEIGHT} tabIndex={0} role="slider" aria-label={m.total_return}
          aria-valuemin={1} aria-valuemax={dates.length} aria-valuenow={cursor==null?dates.length:dates.indexOf(cursor)+1}
          aria-valuetext={label(cursor??end)+' '+curves.map(({row,points},i)=>
            trialLabel(row,zh)+' '+(cursor==null&&points.length?amount(points.at(-1)!.y):observed[i]?amount(observed[i].y):'—')).join(', ')}
          onPointerMove={e=>{const box=e.currentTarget.getBoundingClientRect();setHover({x:e.clientX-box.left,y:e.clientY-box.top});}}
          onPointerLeave={()=>setHover(null)} onBlur={()=>setHover(null)}
          onKeyDown={e=>{
            if(e.key==='Escape'){setHover(null);return;}
            if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
            e.preventDefault();
            const current=dates.indexOf(cursor??end);
            const index=e.key==='Home'?0:e.key==='End'?dates.length-1:current+(e.key==='ArrowLeft'?-1:1);
            setHover({x:x(dates[Math.min(dates.length-1,Math.max(0,index))]),y:BASE/2});
          }}>
          {Array.from({length:ticks+1},(_,i)=>{
            const n=high-i*span/ticks;
            return <g key={i}><line x1={left} y1={y(n)} x2={right} y2={y(n)} stroke="var(--line)"/>
              <text x={left-6} y={y(n)+4} textAnchor="end">{n.toFixed(1)}%</text></g>;
          })}
          {curves.map(c=>c.points.length===1?
            <circle key={c.row.trial_id} cx={x(c.points[0].x)} cy={y(c.points[0].y)} r={3} fill={c.color}/>:
            <polyline key={c.row.trial_id} fill="none" stroke={c.color} strokeWidth={2}
              points={c.points.map(p=>x(p.x)+','+y(p.y)).join(' ')}/>)}
          {cursor!=null&&target&&<g stroke="var(--ink)" strokeDasharray="4 4" pointerEvents="none">
            <line x1={x(cursor)} x2={x(cursor)} y1={TOP} y2={BASE}/>
            <line x1={left} x2={right} y1={y(target.y)} y2={y(target.y)}/>
            {observed.map((p,i)=>p&&<circle key={i} cx={x(cursor)} cy={y(p.y)} r={4} strokeDasharray="none" fill={curves[i].color}/>)}
          </g>}
          <text x={width<450?8:left} y={214}>{label(start)}</text>
          {end!==start&&<text x={right} y={214} textAnchor="end">{label(end)}</text>}
        </svg>
      </>}
    </>}
  </div>;
}
