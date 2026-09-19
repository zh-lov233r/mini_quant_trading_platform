import Link from 'next/link';
import {useCallback,useEffect,useState} from 'react';
import {useI18n} from '@/i18n/provider';
import {projectMessages} from '@/i18n/messages/projects';
import {assignResearchTopic} from '@/api/research-topics';
import {getProject} from '@/api/research-projects';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import ProjectSelect from './ProjectSelect';
import styles from '@/styles/Research.module.css';
export default function TopicProject({id,projectId,onChange}:{id:string;projectId:string|null;onChange:()=>void}){
 const {locale}=useI18n(),m=projectMessages[locale];const [value,setValue]=useState(projectId),[error,setError]=useState(''),[busy,setBusy]=useState(false);useEffect(()=>setValue(projectId),[projectId]);
 const fetcher=useCallback(()=>getProject(projectId||''),[projectId]);const query=useResearchQuery(fetcher,()=>true,Boolean(projectId));
 return <section className={styles.panel}><p>{m.membership}: {projectId?<Link href={`/research/projects/${projectId}`}>{query.data?.project.name||projectId} →</Link>:m.none}</p><details><summary>{m.membership}</summary><ProjectSelect value={value} onChange={setValue}/>{error&&<p role='alert'>{error}</p>}<button className={styles.button} disabled={busy||value===projectId} onClick={async()=>{setBusy(true);setError('');try{await assignResearchTopic(id,value,projectId,crypto.randomUUID());onChange();}catch(e){setError(String(e));}finally{setBusy(false);}}}>{m.assign}</button></details></section>;
}
