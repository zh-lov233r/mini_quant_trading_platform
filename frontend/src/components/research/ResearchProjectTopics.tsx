import TopicOrigin from './TopicOrigin';
import {useCallback,useState} from 'react';
import Link from '@/components/workspace/WorkspaceLink';
import {listResearchTopics} from '@/api/research-topics';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import {SelectControl} from '@/components/workspace/SelectControl';
import {Button} from '@/components/workspace/Button';
import {researchGuideMessages} from '@/i18n/messages/research-guide';
import styles from '@/styles/Research.module.css';
export default function ResearchProjectTopics({projectId}:{projectId:string}){
 const {locale}=useI18n(),zh=locale==='zh-CN';const [text,setText]=useState(''),[search,setSearch]=useState(''),[view,setView]=useState<'all'|'attention'|'running'|'completed'>('all'),[offset,setOffset]=useState(0);
 const query=useResearchQuery(useCallback(()=>listResearchTopics({project_id:projectId,q:search,view,offset,limit:20}),[projectId,search,view,offset]),()=>false);
 return <section className={styles.stack}><h3>{zh?'项目课题':'Project topics'}</h3><form className={styles.toolbar} onSubmit={e=>{e.preventDefault();setSearch(text);setOffset(0);}}><input className={styles.searchInput} aria-label={zh?'搜索课题':'Search topics'} value={text} onChange={e=>setText(e.target.value)}/><Button type='submit'>{zh?'搜索':'Search'}</Button>
   <SelectControl density="compact" aria-label={zh?'课题状态':'Topic status'} value={view}
     onValueChange={value=>{setView(value as typeof view);setOffset(0);}}
     options={(['all','attention','running','completed'] as const).map((value,index)=>({
       value,label:(zh?['全部','待处理','推进中','已完成']:['All','Needs attention','In progress','Completed'])[index]
     }))}/>
 </form>{query.error&&<p role='alert'>{query.error}</p>}{query.data?.items.map(topic=><Link className={styles.card} key={topic.id} href={`/research/${topic.id}`}><strong>{topic.title}</strong><TopicOrigin id={topic.id} origin={topic.summary.creation_origin}/><span>{researchGuideMessages[locale].stages[topic.summary.guide.stage]}</span></Link>)}{query.data&&!query.data.items.length&&<p>{zh?'暂无匹配课题。':'No matching topics.'}</p>}{query.data&&(offset>0||offset+20<query.data.total)&&<div className={styles.toolbar}><Button disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-20))}>{zh?'上一页':'Previous'}</Button><Button disabled={offset+20>=query.data.total} onClick={()=>setOffset(offset+20)}>{zh?'下一页':'Next'}</Button></div>}</section>;
}
