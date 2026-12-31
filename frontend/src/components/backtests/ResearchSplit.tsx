import {useEffect,useRef,useState,type ReactNode} from 'react';
import {useWorkspaceRouter} from '@/components/workspace/WorkspaceTabContext';
import {readPreference,writePreference,usePreference} from '@/components/workspace/preferences';
import type {BacktestReviewTab} from '@/utils/backtestReviewTabs';
import {useBench} from './BacktestDirectory';
import BacktestDetail from './BacktestDetail';
import {useSavedScroll} from './detailState';
import s from './Workbench.module.css';

const clamp=(v:number)=>Math.max(18,Math.min(82,v));

export default function ResearchSplit({topic,children,experiment=false}:{topic:string;children:ReactNode;experiment?:boolean}){
  const router=useWorkspaceRouter();
  const scope='research.'+topic;
  const key='quant.'+scope;
  const explicit=typeof router.query.run==='string'?router.query.run:undefined;
  const [saved,setSaved]=useState(()=>readPreference(key+'.run'));
  const id=topic?(explicit??saved):null;
  const run=id&&/^[a-zA-Z0-9_-]+$/.test(id)?id:'';
  const [section,setSection]=useState<BacktestReviewTab>();
  const [full,setFull]=usePreference<boolean>(key+'.full',false);
  const [ratio,setRatio]=useState(50);
  const container=useRef<HTMLDivElement>(null),m=useBench();
  const scroll=useSavedScroll(key+'.'+run,!!run);
  const left=useSavedScroll(key+'.left.'+(experiment?router.query.experimentId:router.query.tab||'default'),!!topic);
  useEffect(()=>{
    if(!topic)return;
    writePreference(key+'.run',run||null);
    setSaved(run||null);
    if(run)setRatio(clamp(Number(readPreference(key+'.'+run+'.ratio')||readPreference(key+'.ratio'))||50));
    else setSection(undefined);
  },[run,topic,key]);
  function resize(value:number){
    const width=clamp(value);
    setRatio(width);
    writePreference(key+'.ratio',String(width));
    writePreference(key+'.'+run+'.ratio',String(width));
  }
  function select(next:string){
    setFull(false);
    setSaved(next||null);
    if(!next)setSection(undefined);
    writePreference(key+'.run',next||null);
    const query={...router.query};
    if(next)query.run=next;else delete query.run;
    void router.push({pathname:router.pathname,query});
  }
  const maximized=!!run&&full;
  return <div ref={container} className={s.split} data-split={!!run} data-maximized={maximized}>
    <div ref={left} className={s.left} style={{width:run?ratio+'%':'100%'}} aria-hidden={maximized}
      onClickCapture={e=>{
        if(!topic||e.button||e.ctrlKey||e.metaKey||e.altKey||e.shiftKey||!(e.target instanceof Element))return;
        const link=e.target.closest('a');
        const match=link?.getAttribute('href')?.match(/^\/backtests\/([\w-]+)(?:\?|$)/);
        if(!match||link?.target==='_blank')return;
        e.preventDefault();e.stopPropagation();select(match[1]);
      }}>
      <div className={experiment?s.experiment:s.research}>{children}</div>
    </div>
    {run&&<>
      {!maximized&&<div role="separator" tabIndex={0} aria-orientation="vertical" aria-label={m.resize}
        aria-valuenow={Math.round(ratio)} aria-valuemin={18} aria-valuemax={82} className={s.handle}
        onDoubleClick={()=>resize(50)}
        onPointerDown={e=>{e.preventDefault();e.currentTarget.setPointerCapture(e.pointerId);}}
        onPointerMove={e=>{
          if(!e.currentTarget.hasPointerCapture(e.pointerId))return;
          const box=container.current!.getBoundingClientRect();
          resize((e.clientX-box.left)*100/box.width);
        }}
        onKeyDown={e=>{
          if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();resize(ratio+(e.key==='ArrowLeft'?-3:3));}
          if(e.key==='Home')resize(50);
        }}/>}
      <section className={s.right} aria-label={m.directory}>
        <div className={s.tools}><strong>{m.directory} · {run.slice(0,8)}</strong>
          <button onClick={()=>setFull(!full)}>{full?m.restore:m.full}</button>
          <button aria-label={m.close} title={m.close} onClick={()=>select('')}>×</button>
        </div>
        <div className={s.scroll} ref={scroll} key={run}>
          <BacktestDetail runId={run} scope={scope} embedded previous={section} onSection={setSection}/>
        </div>
      </section>
    </>}
  </div>;
}
