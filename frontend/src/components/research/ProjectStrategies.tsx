import {useCallback,useRef,useState} from 'react';
import Link from '@/components/workspace/WorkspaceLink';
import {Button,buttonClassName} from '@/components/workspace/Button';
import {SelectControl} from '@/components/workspace/SelectControl';
import {useI18n} from '@/i18n/provider';
import {useResearchQuery} from '@/hooks/useResearchQuery';
import {getProjectStrategies,linkProjectStrategy,updateProjectStrategy,unlinkProjectStrategy} from '@/api/project-workbench';
import {listStrategyFamilies,listStrategyVersions} from '@/api/strategies';
import type {ProjectStrategyPurpose,ProjectStrategyVersion} from '@/types/project-workbench';
import type {StrategyOut} from '@/types/strategy';
import {projectWorkbenchMessages} from '@/i18n/messages/project-workbench';
import {getStrategyCategoryPresentation} from '@/utils/strategy';
import styles from '@/styles/Research.module.css';

const purposes=['baseline','optimize','compare','outcome'] as const;
function VersionLink({projectId,version,onChange,disabled}:{projectId:string;version:ProjectStrategyVersion;onChange:()=>Promise<unknown>;disabled:boolean}){
 const {locale}=useI18n(),m=projectWorkbenchMessages[locale];
 const [purpose,setPurpose]=useState<ProjectStrategyPurpose>(version.manual_link?.purpose??'compare');
 const [note,setNote]=useState(version.manual_link?.note??''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 async function act(remove=false){if(!version.manual_link)return;setBusy(true);setError('');try{if(remove)await unlinkProjectStrategy(projectId,version.strategy_id,version.manual_link.revision);else await updateProjectStrategy(projectId,version.strategy_id,{purpose,note,revision:version.manual_link.revision});await onChange();}catch(e){setError(String(e));}finally{setBusy(false);}}
 return <li className={styles.card}><div className={styles.toolbar}><Link href={`/strategies/${version.strategy_id}`}>v{version.version}</Link><span>{getStrategyCategoryPresentation(version.strategy_type,locale).label}</span><span>{version.status}</span>{version.is_current&&<span>{m.current}</span>}<span>{version.algorithm_revision===null?m.unknown:`r${version.algorithm_revision}`}</span></div>
  {version.derived.length>0&&<div>{m.derived} <ul>{version.derived.map(source=><li key={`${source.kind}:${source.id}`}><Link href={source.href}>{source.title}</Link> · {source.kind}</li>)}</ul></div>}
  {version.execution_unavailable_reason&&<p role='status'>{version.execution_unavailable_reason}</p>}
  {version.manual_link&&<form className={styles.stack} onSubmit={e=>{e.preventDefault();void act();}}><SelectControl aria-label={m.purpose} value={purpose} onValueChange={v=>setPurpose(v as ProjectStrategyPurpose)} options={purposes.map(value=>({value,label:m[value]}))}/><label>{m.note}<textarea value={note} maxLength={2000} onChange={e=>setNote(e.target.value)}/></label><div className={styles.toolbar}><Button type='submit' disabled={disabled||busy}>{m.save}</Button><Button disabled={disabled||busy} onClick={()=>void act(true)}>{m.remove}</Button></div></form>}
  {error&&<p role='alert'>{error}</p>}
 </li>;
}
export default function ProjectStrategies({projectId,archived}:{projectId:string;archived:boolean}){
 const {locale}=useI18n(),m=projectWorkbenchMessages[locale];
 const [offset,setOffset]=useState(0),[search,setSearch]=useState(''),[familyId,setFamilyId]=useState(''),[versions,setVersions]=useState<StrategyOut[]>([]),[versionId,setVersionId]=useState(''),[purpose,setPurpose]=useState<ProjectStrategyPurpose>('compare'),[note,setNote]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const query=useResearchQuery(useCallback(()=>getProjectStrategies(projectId,offset),[projectId,offset]),()=>true);
 const families=useResearchQuery(useCallback(()=>listStrategyFamilies({q:search,limit:20}),[search]),()=>true);
 const familyRequest=useRef(0);
 async function chooseFamily(id:string){const request=++familyRequest.current;setFamilyId(id);setVersionId('');setVersions([]);setError('');try{const rows=await listStrategyVersions(id);if(request===familyRequest.current)setVersions(rows);}catch(e){if(request===familyRequest.current)setError(String(e));}}
 async function save(){setBusy(true);setError('');try{await linkProjectStrategy(projectId,versionId,purpose,note);setVersionId('');setNote('');await query.refresh();}catch(e){setError(String(e));}finally{setBusy(false);}}
 return <section className={styles.stack} aria-label={m.strategies}><div className={styles.toolbar}><h2>{m.strategies}</h2>{!archived&&<Link className={buttonClassName('primary')} href={`/strategies/new?projectId=${projectId}`}>{m.newStrategy}</Link>}</div>
  {(error||query.error)&&<p role='alert'>{error||query.error}</p>}{query.loading&&!query.data&&<p role='status'>{m.loading}</p>}
  {!archived&&<details><summary>{m.linkStrategy}</summary><form className={styles.stack} onSubmit={e=>{e.preventDefault();void save();}}><label>{m.familySearch}<input value={search} onChange={e=>setSearch(e.target.value)}/></label>{families.error&&<p role='alert'>{families.error}</p>}<SelectControl aria-label={m.selectFamily} value={familyId} placeholder={m.selectFamily} onValueChange={id=>void chooseFamily(id)} options={(families.data?.items??[]).map(f=>({value:f.current?.id??f.matched_version.id,label:`${f.name} · ${f.strategy_key}`}))}/><SelectControl aria-label={m.version} value={versionId} placeholder={m.selectVersion} onValueChange={setVersionId} options={versions.map(v=>({value:v.id,label:`v${v.version} · ${v.strategy_type} · ${v.status}`}))}/><SelectControl aria-label={m.purpose} value={purpose} onValueChange={v=>setPurpose(v as ProjectStrategyPurpose)} options={purposes.map(value=>({value,label:m[value]}))}/><label>{m.note}<textarea value={note} maxLength={2000} onChange={e=>setNote(e.target.value)}/></label><Button type='submit' disabled={busy||!versionId}>{m.linkStrategy}</Button></form></details>}
  {query.data&&<p>{query.data.total} {m.strategies} · {query.data.version_count} {m.version}</p>}
  {query.data?.items.map(family=><section key={family.strategy_key}><div className={styles.toolbar}><h3>{family.name}</h3>{family.current_strategy_id&&family.current_version!==null&&<Link href={`/strategies/${family.current_strategy_id}`}>{m.current} v{family.current_version}</Link>}</div><small>{family.strategy_key}</small><ul>{family.versions.map(version=><VersionLink key={`${version.strategy_id}:${version.manual_link?.revision}`} projectId={projectId} version={version} onChange={query.refresh} disabled={archived}/>)}</ul></section>)}
  {query.data&&!query.data.total&&<p>{m.emptyStrategies}</p>}
  {query.data&&<div className={styles.toolbar}><Button disabled={offset===0} onClick={()=>setOffset(Math.max(0,offset-20))}>{m.previous}</Button><Button disabled={offset+20>=query.data.total} onClick={()=>setOffset(offset+20)}>{m.next}</Button><Button onClick={()=>void query.refresh()}>{m.retry}</Button></div>}
 </section>;
}
