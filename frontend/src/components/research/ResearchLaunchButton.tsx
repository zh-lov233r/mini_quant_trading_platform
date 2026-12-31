import {useCallback,useState} from 'react';
import Link from '@/components/workspace/WorkspaceLink';
import {useWorkspaceRouter as useRouter} from '@/components/workspace/WorkspaceTabContext';
import {Button,buttonClassName} from '@/components/workspace/Button';
import {WorkspaceDialog} from '@/components/workspace/WorkspaceDialog';
import {SelectControl} from '@/components/workspace/SelectControl';
import {useI18n} from '@/i18n/provider';
import {researchContextMessages} from '@/i18n/messages/research-context';
import {listConversations} from '@/api/research-projects';
import {conversationHref,sourceConversationHref} from '@/utils/researchNavigation';
import {researchNavigationMessages} from '@/i18n/messages/research-navigation';
import {getResearchContext,updateResearchContext} from '@/api/research-context';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import type {ContextScope} from '@/types/research-context';
import ProjectSelect from './ProjectSelect';
import styles from '@/styles/Research.module.css';
export default function ResearchLaunchButton({sourceType,sourceId,sourceName,sourceVersion}:{
  sourceType:'strategy'|'backtest';sourceId:string;sourceName:string;sourceVersion:number;
}) {
  const {locale}=useI18n(),m=researchContextMessages[locale],n=researchNavigationMessages[locale],router=useRouter();
  const [open,setOpen]=useState(false),[project,setProject]=useState<string|null>(null);
  const [offset,setOffset]=useState(0),[choice,setChoice]=useState('');
  const [busy,setBusy]=useState(false),[error,setError]=useState('');
  const [independent,setIndependent]=useState(true);
  const scopeReady=independent||!!project;
  const entries=useResearchQuery(useCallback(()=>listConversations(independent?
    {independent_only:true,offset,limit:20}:{project_id:project!,offset,limit:20}
  ),[project,offset,independent]),()=>true,open&&scopeReady);
  const chosen=entries.data?.items.find(item=>item.entry_id===choice);
  function changePage(value:number) {
    setOffset(value);
    setChoice('');
    setError('');
  }
  async function attach() {
    if(!chosen||busy)return;
    setBusy(true);
    setError('');
    try {
      const scope:ContextScope=chosen.draft_id?{kind:'draft',id:chosen.draft_id}:{kind:'topic',id:chosen.topic_id!};
      const context=await getResearchContext(scope);
      const references=context.items.map(item=>item.reference).filter(ref=>ref.kind!==sourceType||ref.id!==sourceId);
      await updateResearchContext(scope,context.revision,[...references,{kind:sourceType,id:sourceId}],crypto.randomUUID());
      await router.push(conversationHref(chosen));
    } catch(e) {
      setError(e instanceof Error?e.message:String(e));
    } finally {
      setBusy(false);
    }
  }
  return <WorkspaceDialog open={open} onOpenChange={setOpen} triggerLabel={m.addToResearch} title={m.addToResearch} size="form">
    <div className={styles.stack}>
      <p>{sourceName} · v{sourceVersion}</p>
      <label><input type="checkbox" checked={independent} disabled={busy}
        onChange={e=>{setIndependent(e.target.checked);changePage(0);}}/> {n.independent}</label>
      {!independent&&<ProjectSelect value={project} onChange={value=>{setProject(value);changePage(0);}}/>}
      {scopeReady&&<>
        <Link className={buttonClassName('primary')} href={sourceConversationHref(sourceType,sourceId,sourceName,independent?null:project)}>
          {m.newResearch}
        </Link>
        <h3>{m.existingResearch}</h3>
        <label className={styles.label}>{m.chooseResearch}
          <SelectControl aria-label={m.chooseResearch} value={choice} disabled={busy||entries.loading} onValueChange={setChoice}
            options={[{value:'',label:m.chooseResearch},...(entries.data?.items??[]).map(item=>({value:item.entry_id,label:item.title}))]}/>
        </label>
        <div className={styles.toolbar}>
          <Button disabled={busy||!offset} onClick={()=>changePage(Math.max(0,offset-20))}>{m.previous}</Button>
          <Button disabled={busy||!entries.data||offset+20>=entries.data.total} onClick={()=>changePage(offset+20)}>{m.next}</Button>
        </div>
        {entries.data&&!entries.data.total&&<p>{n.noConversations}</p>}
        <Button variant="primary" disabled={busy||!chosen||entries.loading} onClick={()=>void attach()}>{m.addToResearch}</Button>
      </>}
      {(error||entries.error)&&<p role="alert" className={styles.error}>{error||entries.error}</p>}
    </div>
  </WorkspaceDialog>;
}
