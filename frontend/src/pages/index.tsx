import {useCallback} from 'react';
import AppShell,{PageActionLink} from '@/components/AppShell';
import Link from '@/components/workspace/WorkspaceLink';
import TopicOrigin from '@/components/research/TopicOrigin';
import ConversationBrowser from '@/components/research/ConversationBrowser';
import {useBench,ExperimentRow,RunLink,QueryState,useCatalog} from '@/components/backtests/BacktestDirectory';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {listConversations} from '@/api/research-projects';
import {listBacktestTasks} from '@/api/backtests';
import {useI18n} from '@/i18n/provider';
import {conversationHref} from '@/utils/researchNavigation';
import {navigationStatus} from '@/utils/researchNavigationStatus';
import {backtestTaskStageLabel} from '@/utils/backtestTasks';
import s from '@/components/backtests/Workbench.module.css';
import home from '@/styles/Home.module.css';
import type {ResearchNotice} from '@/utils/researchNavigationStatus';

function topicStatus(notice:ResearchNotice) {
  if (['failed','service_offline','verification_failed','uncertain'].includes(notice)) return {icon:'!',tone:'error'};
  if (['concluded','adopted'].includes(notice)) return {icon:'✓',tone:'done'};
  if (['ai_working','executing','analyzing','verifying'].includes(notice)) return {icon:'▶',tone:'active'};
  if (notice==='cancelled') return {icon:'−',tone:'muted'};
  return {icon:'◇',tone:'review'};
}

function Topics({attention=false}:{attention?:boolean}){
  const m=useBench(),{locale}=useI18n();
  const query=useResearchQuery(useCallback(()=>listConversations({view:attention?'attention':'all',limit:5}),[attention]),()=>true,true,{refreshOnVisible:true});
  const updated=new Intl.DateTimeFormat(locale,{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  return <section className={s.card}>
    <header><h2>{attention?m.attention:m.recent}</h2>{attention&&<small>{query.data?.total??'—'}</small>}
      {(!attention||(query.data?.total??0)>5)&&<ConversationBrowser initialView={attention?'attention':'all'} triggerLabel={m.more+' →'}/>}</header>
    <QueryState query={query}>{query.data?.items.map(item=>{
      const status=topicStatus(item.notice);
      return <Link key={item.entry_id} className={home.topic} href={conversationHref(item)}
        title={[item.title,item.project_name].filter(Boolean).join(' · ')}>
        <strong>{item.title}</strong>
        <div className={home.meta}>
          <TopicOrigin id={item.topic_id||item.entry_id} origin={item.creation_origin}/>
          <time dateTime={item.last_activity_at}>{updated.format(new Date(item.last_activity_at))}</time>
          <span data-tone={status.tone}><b aria-hidden="true">{status.icon}</b> {navigationStatus(item.notice,locale)}</span>
        </div>
        {item.project_name&&<small>{item.project_name}</small>}
      </Link>;
    })}</QueryState>
  </section>;
}

function Recent(){
  const m=useBench();
  const q=useCatalog({limit:6});
  return <section className={s.card}>
    <header><h2>{m.runs}</h2><Link href="/backtests">{m.more} →</Link></header>
    <QueryState query={q}>{q.data?.items.map(item=>item.source==='research'&&item.count!=null?
      <ExperimentRow item={item} key={item.experiment_id} home/>:
      <RunLink row={item} key={item.run_id||item.evidence_id} origin="home"/>)}</QueryState>
  </section>;
}

function Active(){
  const m=useBench(),{locale}=useI18n();
  const q=useResearchQuery(useCallback(()=>listBacktestTasks({stage:'active',limit:5}),[]),()=>false,true,{
    refreshOnVisible:true,pollMs:data=>data?.total===0?30000:5000
  });
  return <section className={s.card}>
    <header><h2>{m.active} · {q.data?.total??'—'}</h2><Link href="/backtest-tasks">{m.tasks} →</Link></header>
    <QueryState query={q}>{q.data?.items.map(task=>
      <Link key={task.task_key} href={task.experiment_id?'/research/experiments/'+task.experiment_id:task.run_id?'/backtests?run='+task.run_id:'/backtest-tasks'} className={s.entry}>
        <div><b>{task.experiment_name||task.strategy_name||task.task_key}</b><small>{m[task.source]}</small></div>
        <small>{backtestTaskStageLabel(task.stage,locale==='zh-CN')}</small>
      </Link>)}</QueryState>
  </section>;
}

export default function Home(){
  const m=useBench();
  return <AppShell title={m.home} subtitle={m.start} actions={<>
    <PageActionLink href="/research/new" primary>＋ {m.newTopic}</PageActionLink>
    <PageActionLink href="/backtests?create=1">＋ {m.newRun}</PageActionLink>
  </>}>
    <div className={s.home}><div><Topics/><Topics attention/></div><div><Recent/><Active/></div></div>
  </AppShell>;
}
