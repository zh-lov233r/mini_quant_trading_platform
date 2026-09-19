import Link from 'next/link';
import {flowMessages} from '@/i18n/messages/workbench';
import {useRouter} from 'next/router';
import {useCallback,useEffect,useState} from 'react';
import AppShell from '@/components/AppShell';
import {WorkspaceDialog} from '@/components/workspace/WorkspaceDialog';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import {projectMessages} from '@/i18n/messages/projects';
import {listProjects,createProject} from '@/api/research-projects';
import {pageOffset,queryText} from '@/utils/researchNavigation';
import ProjectForm from './ProjectForm';
import styles from '@/styles/Research.module.css';
export function ProjectNavigation(){const {locale}=useI18n(),m=projectMessages[locale];return <nav className={styles.toolbar} aria-label={m.title}><Link className={styles.button} href='/research'>{m.projects}</Link><Link className={styles.button} href='/research?mode=topics'>{m.allTopics}</Link><Link className={styles.button} href='/research?mode=unassigned'>{m.unassigned}</Link></nav>;}
export default function ProjectHome(){
 const router=useRouter(),{locale}=useI18n(),m=projectMessages[locale];const q=queryText(router.query.q),archived=router.query.archived==='1',offset=pageOffset(router.query.offset);const [search,setSearch]=useState(q),[creating,setCreating]=useState(false);
 useEffect(()=>setSearch(q),[q]);
 const fetcher=useCallback(()=>listProjects(q,archived,offset),[q,archived,offset]);const query=useResearchQuery(fetcher,()=>false,router.isReady);
 function navigate(values:Record<string,string|number>){void router.push({pathname:'/research',query:{q,archived:archived?'1':'0',offset,...values}},undefined,{shallow:true});}
 return <AppShell title={m.title} subtitle={m.intro} actions={<WorkspaceDialog title={m.create} triggerLabel={m.create} triggerTone='primary' size='form' open={creating} onOpenChange={setCreating}><ProjectForm onSave={async(input,key)=>{const p=await createProject(input,key);await router.push(`/research/projects/${p.id}`);}}/></WorkspaceDialog>}>
 <div className={styles.stack}><ProjectNavigation/><section className={styles.panel}><div className={styles.toolbar}><button className={styles.button} aria-pressed={!archived} onClick={()=>navigate({archived:'0',offset:0})}>{m.active}</button><button className={styles.button} aria-pressed={archived} onClick={()=>navigate({archived:'1',offset:0})}>{m.archived}</button></div><form className={styles.toolbar} onSubmit={e=>{e.preventDefault();navigate({q:search.trim(),offset:0});}}><input className={`${styles.input} ${styles.search}`} aria-label={m.search} value={search} maxLength={200} onChange={e=>setSearch(e.target.value)}/><button className={styles.button}>{m.search}</button></form>
 {query.error&&<p role='alert' className={styles.error}>{query.error}</p>}{!query.data?<p>{m.loading}</p>:!query.data.items.length?<p>{q?m.noMatches:m.empty}</p>:query.data.items.map(p=><Link className={styles.card} href={`/research/projects/${p.id}`} key={p.id}><div className={styles.rowBody}><strong>{p.name}</strong><p>{p.goal}</p><p className={styles.small}>{p.topic_count} {m.count} · {flowMessages[locale].attention} {p.attention_count} · {flowMessages[locale].progressing} {p.progressing_count} · {new Date(p.updated_at).toLocaleString(locale)}</p></div></Link>)}
 <div className={styles.footer}><button className={styles.button} disabled={!offset} onClick={()=>navigate({offset:Math.max(0,offset-20)})}>{m.previous}</button><span>{Math.floor(offset/20)+1}</span><button className={styles.button} disabled={!query.data||offset+20>=query.data.total} onClick={()=>navigate({offset:offset+20})}>{m.next}</button></div></section></div></AppShell>;
}
