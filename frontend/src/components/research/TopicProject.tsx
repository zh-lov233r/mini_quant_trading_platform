import { Button } from "@/components/workspace/Button";
import Link from '@/components/workspace/WorkspaceLink';
import {useCallback,useEffect,useState} from 'react';
import {useI18n} from '@/i18n/provider';
import {projectMessages} from '@/i18n/messages/projects';
import {assignResearchTopic} from '@/api/research-topics';
import {getProject} from '@/api/research-projects';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import ProjectSelect from './ProjectSelect';
import styles from '@/styles/Research.module.css';
export default function TopicProject({id,projectId,onChange}:{id:string;projectId:string;onChange:()=>void}){
 const {locale}=useI18n(),m=projectMessages[locale];const [value,setValue]=useState(projectId),[error,setError]=useState(''),[busy,setBusy]=useState(false);useEffect(()=>setValue(projectId),[projectId]);
 const fetcher=useCallback(()=>getProject(projectId),[projectId]);const query=useResearchQuery(fetcher,()=>true);
 return <section className={styles.panel}><p>{m.membership}: <Link href={`/research/projects/${projectId}`}>{query.data?.project.name||projectId} →</Link></p><details><summary>{m.membership}</summary><ProjectSelect value={value} onChange={setValue}/>{error&&<p role='alert'>{error}</p>}<Button type="submit" variant="secondary" className={styles.button} disabled={busy||value===projectId} onClick={async()=>{setBusy(true);setError('');try{await assignResearchTopic(id,value,projectId,crypto.randomUUID());onChange();}catch(e){setError(String(e));}finally{setBusy(false);}}}>{m.assign}</Button></details></section>;
}
