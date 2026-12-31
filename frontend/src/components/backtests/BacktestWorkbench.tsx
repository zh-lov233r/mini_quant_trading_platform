import {useState} from 'react';
import AppShell,{PageActionLink} from '@/components/AppShell';
import {useWorkspaceRouter} from '@/components/workspace/WorkspaceTabContext';
import type {BacktestReviewTab} from '@/utils/backtestReviewTabs';
import {BacktestDirectory,useBench,useCatalog,QueryState} from './BacktestDirectory';
import ExperimentCompare from './ExperimentCompare';
import BacktestDetail from './BacktestDetail';
import {useSavedScroll} from './detailState';
import s from './Workbench.module.css';

export default function BacktestWorkbench(){
  const {query}=useWorkspaceRouter(),m=useBench();
  const latest=useCatalog({limit:1},!query.run&&!query.experiment);
  const item=latest.data?.items[0];
  const run=String(query.run||(!query.experiment&&item?.run_id)||'');
  const experiment=String(query.experiment||item?.experiment_id||'');
  const [section,setSection]=useState<BacktestReviewTab>();
  const scroll=useSavedScroll(run?'quant.backtests.'+run:'compare.'+experiment);
  return <AppShell title={m.directory} contentMode="conversation" navigation={<BacktestDirectory/>}
    actions={<><PageActionLink href="/backtests?manage=1">{m.manage}</PageActionLink>
      <PageActionLink primary href="/backtests?create=1">＋ {m.newRun}</PageActionLink></>}>
    <div ref={scroll} className={s.scroll} key={run||experiment}>
      {run?<BacktestDetail runId={run} embedded previous={section} onSection={setSection}/>:
        experiment?<ExperimentCompare id={experiment} key={experiment}/>:<QueryState query={latest}>{null}</QueryState>}
    </div>
  </AppShell>;
}
