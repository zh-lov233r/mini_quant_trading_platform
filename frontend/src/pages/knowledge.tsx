import AppShell from '@/components/AppShell';
import {Button} from '@/components/workspace/Button';
import Link from '@/components/workspace/WorkspaceLink';
import {useWorkspaceRouter as useRouter} from '@/components/workspace/WorkspaceTabContext';
import {useI18n} from '@/i18n/provider';
import {knowledgeMessages} from '@/i18n/messages/knowledge';
import KnowledgeItems from '@/components/knowledge/KnowledgeItems';
import KnowledgeJobs from '@/components/knowledge/KnowledgeJobs';
import KnowledgeSettings from '@/components/knowledge/KnowledgeSettings';
import KnowledgeHistoryScan from '@/components/knowledge/KnowledgeHistoryScan';
import KnowledgeUpload from '@/components/knowledge/KnowledgeUpload';
import styles from '@/styles/Research.module.css';

const tabs=['items','upload','jobs','history','config'] as const;
export default function KnowledgePage(){
 const {locale}=useI18n(),m=knowledgeMessages[locale],router=useRouter();
 const tab=tabs.find(value=>value===router.query.section)??'items';
 const itemId=typeof router.query.item_id==='string'?router.query.item_id:undefined;
 const projectId=typeof router.query.project_id==='string'?router.query.project_id:undefined;
 function select(section:typeof tabs[number],global=false){void router.push({pathname:'/knowledge',query:{...(projectId&&!global?{project_id:projectId}:{}),section}},undefined,{shallow:true});}
 function filterProject(id:string){void router.push({pathname:'/knowledge',query:{section:tab,...(id?{project_id:id}:{})}},undefined,{shallow:true});}
 return <AppShell title={m.title} subtitle={m.needsReview}><div className={styles.stack}><nav className={styles.tabs} aria-label={m.title}>{tabs.map(value=><Button key={value} aria-pressed={value===tab} onClick={()=>select(value)}>{m[value]}</Button>)}</nav>{projectId&&<div className={styles.toolbar}><Link href={`/research/projects/${projectId}?project_tab=knowledge`}>{m.backProject}</Link><Button onClick={()=>filterProject('')}>{m.allProjects}</Button></div>}{tab==='items'&&<KnowledgeItems key={`${projectId}:${itemId}`} projectId={projectId} initialItemId={itemId}/>} {tab==='upload'&&<KnowledgeUpload onQueued={()=>select('jobs',true)}/>} {tab==='jobs'&&<KnowledgeJobs projectId={projectId}/>} {tab==='history'&&<KnowledgeHistoryScan key={projectId??'all'} projectId={projectId} onProjectChange={filterProject} onQueued={()=>select('jobs')}/>} {tab==='config'&&<KnowledgeSettings/>}</div></AppShell>;
}
