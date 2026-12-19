import {useCallback,useState} from 'react';
import {listProjects} from '@/api/research-projects';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {useI18n} from '@/i18n/provider';
import {projectMessages} from '@/i18n/messages/projects';
import {SelectControl} from '@/components/workspace/SelectControl';
import styles from '@/styles/Research.module.css';
export default function ProjectSelect({value,onChange}:{value:string|null;onChange:(value:string)=>void}) {
 const {locale}=useI18n(),m=projectMessages[locale];const [search,setSearch]=useState('');
 const fetcher=useCallback(()=>listProjects(search,false,0,100),[search]);const query=useResearchQuery(fetcher,()=>true);
 const options=[...(value&&!query.data?.items.some(p=>p.id===value)?[{value,label:value}]:[]),...(query.data?.items||[]).map(p=>({value:p.id,label:p.name}))];
 return <div className={styles.stack}><label className={styles.label}>{m.search}<input className={`${styles.input} ${styles.search}`} value={search} maxLength={200} onChange={e=>setSearch(e.target.value)}/></label><label className={styles.label}>{m.membership}<SelectControl aria-label={m.membership} value={value||''} placeholder={m.choose} options={options} onValueChange={onChange}/></label>{query.data&&!query.data.items.length&&<p className={styles.small}>{search?m.noMatches:m.createFirst}</p>}{query.error&&<p role='alert'>{query.error}</p>}</div>;
}
