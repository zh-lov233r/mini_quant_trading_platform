import {useRef,useState} from 'react';
import {ApiError} from '@/api/client';
import {assignResearchTopic} from '@/api/research-topics';
import {assignResearchDraft} from '@/api/research-task-drafts';
import {Button} from '@/components/workspace/Button';
import {WorkspaceDialog} from '@/components/workspace/WorkspaceDialog';
import {useI18n} from '@/i18n/provider';
import {projectMessages} from '@/i18n/messages/projects';
import {researchNavigationMessages} from '@/i18n/messages/research-navigation';
import type {ResearchNavigationItem} from '@/types/research-projects';
import ProjectSelect from './ProjectSelect';
import styles from '@/styles/Research.module.css';

export type MembershipTarget = Pick<ResearchNavigationItem,
  'title'|'topic_id'|'draft_id'|'intake_project_id'|'current_project_id'|'project_id'>;

export default function TopicProject({target,onClose,onChange}: {
  target: MembershipTarget; onClose: () => void; onChange: () => void;
}) {
  const {locale}=useI18n(),m=projectMessages[locale],n=researchNavigationMessages[locale];
  const [value,setValue]=useState<string|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const key=useRef(''),locked=useRef(false);
  async function save() {
    if (!value || locked.current) return;
    locked.current=true;
    setBusy(true);
    setError('');
    key.current ||= crypto.randomUUID();
    try {
      if (target.topic_id) {
        await assignResearchTopic(target.topic_id,value,target.project_id,key.current);
      } else {
        await assignResearchDraft({projectId:target.intake_project_id!,draftId:target.draft_id!},
          value,target.current_project_id || target.project_id,key.current);
      }
      onChange();
      onClose();
    } catch (e) {
      if (e instanceof ApiError && e.status===409) {
        setError(e.code==='project_scope_busy'?n.busy:e.code==='project_archived'?n.archivedHint:n.changed);
        onChange();
      } else setError(e instanceof Error ? e.message : String(e));
    } finally {
      locked.current=false;
      setBusy(false);
    }
  }
  return <WorkspaceDialog title={target.current_project_id?n.change:n.move} open
    onOpenChange={open=>{if(!open&&!busy)onClose();}} size="form">
    <div className={styles.stack}>
      <strong>{target.title}</strong>
      <ProjectSelect value={value} onChange={id=>{setValue(id);key.current='';}}/>
      {error&&<p role="alert" className={styles.error}>{error}</p>}
      <Button variant="primary" disabled={busy||!value||value===target.current_project_id||error===n.changed} onClick={()=>void save()}>
        {busy?m.loading:m.assign}
      </Button>
    </div>
  </WorkspaceDialog>;
}
